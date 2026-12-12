r"""lavender: AppleAVE2Driver, stage 1 - the video encoder service iOS looks for, answering and writing down (patch 1406, DIAG).

Photos (HEIC: HEVC through VideoToolbox) and Live Photo movies need a hardware encoder: VideoToolbox's only H.264 /
HEVC encoders (AppleVideoEncoder.bundle) open the IOService AppleAVE2Driver (user client type 1; 2 = optical flow)
and fail with kVTCouldNotFindVideoEncoderErr (-12908) without it. This stage answers the session set-up and writes
down what the encoder asks, before the frames go to the Venus encoder.

The contract (all IOConnectCallStructMethod; every struct starts with magic 0x1ccf0 / 0xe290, +8 a time, +0x10 the
client ID, +0x14 an argument):
  sel 0  create, 0x4d0 in: +0x10 codec (0 H.264, 1 HEVC), +0x14 the mailbox IOSurface (16 slots of 0x72d8);
         out 8: { device ID 7 (A11: one core), client ID }
  sel 2  (async) the completion port: struct +0x18 callback, +0x20 refcon; completions = (result, { slot seq, 0, 0 }): three words, fewer reach the callback as values, not an array
  sel 3  pre-init, sel 4 init: 0x39c70 in (through a descriptor): 0x348 header (+0x94 the slot seq, +0x9c the
         parameter-set surface, +0x148 / +0x198 / +0x1e8 the coded buffers / coded headers / slice headers [20]) and
         the 0x39928-byte configuration (width +0xaf8, height +0xafc). The init reply slot carries those IDs at
         +0xcc / +0x11c / +0x16c.
  sel 7  encode a frame: +0x14 slot seq, +0x18 frame number; the slot: +0x30 command 0x4569, +0x9c the input
         surface. Not done in this stage: refused.
  sel 1 delete, 5 stop, 6 complete frames, 8 reset between passes: accepted.

Boot-args: lv_ave=0 no service; lv_ave_log=N first N calls logged (default 100).
Lines: "LV AVE: ..."

usage: python mk_ave.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


open(f'{tree}/iokit/Kernel/arm/LavenderAve.cpp', 'w', newline='\n').write(r'''/*
 * lavender (xnu/src/mk_ave.py): AppleAVE2Driver - the video encoder service of VideoToolbox (lv_ave, default 1).
 */
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <libkern/OSAtomic.h>
#include "SweetSurface.h"

extern "C" int proc_selfname(char *buf, int size);
extern "C" void lv_ave_start(void);
extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);

#define LOG(fmt, ...)       IOLog("LV AVE: " fmt "\n", ##__VA_ARGS__)

#define AVE_SLOT        0x72d8u
#define AVE_SLOTS       16u

static uint32_t s_ave_log = 100;
static volatile SInt32 s_ave_n;
static volatile SInt32 s_ave_client;

class AppleAVE2Driver : public IOService {
	OSDeclareDefaultStructors(AppleAVE2Driver);
public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(AppleAVE2Driver, IOService);

bool
AppleAVE2Driver::start(IOService *provider)
{
	if (!IOService::start(provider)) {
		return false;
	}
	setProperty(kIOUserClientClassKey, "AppleAVE2UserClient");
	registerService();
	return true;
}

class AppleAVE2UserClient : public IOUserClient {
	OSDeclareDefaultStructors(AppleAVE2UserClient);
	char fWho[24];
	uint32_t fType, fClient, fCodec, fMailbox;
	uint64_t fRef[kOSAsyncRef64Count];       /* the async reference of sel 2 (as the ISP keeps its buffers') */
	uint32_t fNref;
	uint64_t fCb, fRefcon;
	task_t fTask;
public:
	bool initWithTask(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties) APPLE_KEXT_OVERRIDE;
	IOReturn clientClose(void) APPLE_KEXT_OVERRIDE;
	IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
	    IOExternalMethodDispatch *dispatch, OSObject *target, void *reference) APPLE_KEXT_OVERRIDE;
	void complete(uint32_t seq, IOReturn r);
	uint8_t *slot(uint32_t seq, SweetSurface **hold);
};

OSDefineMetaClassAndStructors(AppleAVE2UserClient, IOUserClient);

bool
AppleAVE2UserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties)
{
	if (!IOUserClient::initWithTask(owningTask, securityID, type, properties)) {
		return false;
	}
	fTask = owningTask;
	fType = type;
	proc_selfname(fWho, sizeof(fWho));
	if ((uint32_t)s_ave_n < s_ave_log) {
		LOG("open type %u by %s", (unsigned)type, fWho);
	}
	return true;
}

IOReturn
AppleAVE2UserClient::clientClose(void)
{
	if ((uint32_t)s_ave_n < s_ave_log) {
		LOG("client %u closed by %s", fClient, fWho);
	}
	terminate();
	return kIOReturnSuccess;
}

void
AppleAVE2UserClient::complete(uint32_t seq, IOReturn r)
{
	if (fNref == 0 || fCb == 0) {
		return;
	}
	OSAsyncReference64 ref;
	bzero(ref, sizeof(ref));
	memcpy(ref, fRef, sizeof(uint64_t) * fNref);
	ref[kIOAsyncCalloutFuncIndex] = (io_user_reference_t)fCb;
	ref[kIOAsyncCalloutRefconIndex] = (io_user_reference_t)fRefcon;
	/* three words: IOKitLib calls a callback with 0, 1 or 2 words as (refcon, result[, a0[, a1]]), the values
	 * themselves; only from 3 words on as (refcon, result, args, n). FrameDone wants the array (seq 0 was "args == NULL"). */
	io_user_reference_t a[3] = { seq, 0, 0 };
	IOReturn e = sendAsyncResult64(ref, r, a, 3);
	if ((uint32_t)s_ave_n < s_ave_log) {
		LOG("  client %u: completion seq %u result %#x -> %#x", fClient, seq, r, e);
	}
}

/* the mailbox slot of a sequence number (the surface held in *hold) */
uint8_t *
AppleAVE2UserClient::slot(uint32_t seq, SweetSurface **hold)
{
	*hold = sweet_surface_copy(fMailbox);
	uint8_t *va = *hold != NULL ? (uint8_t *)(*hold)->kernelAddress() : NULL;
	if (va == NULL || (*hold)->allocSize < AVE_SLOTS * AVE_SLOT) {
		OSSafeReleaseNULL(*hold);
		return NULL;
	}
	sweet_dcache_flush((vm_offset_t)va, AVE_SLOTS * AVE_SLOT);
	return va + (seq % AVE_SLOTS) * AVE_SLOT;
}

static uint32_t ave_u32(const uint8_t *p, uint32_t off);

/* the newest valid mailbox slot carrying command cmd: its sequence number (or ~0) */
static uint32_t
ave_find(const uint8_t *mb, uint32_t cmd, bool say)
{
	uint32_t best = ~0u;
	for (uint32_t i = 0; i < AVE_SLOTS; i++) {
		const uint8_t *s = mb + i * AVE_SLOT;
		if (say && (s[0] != 0 || ave_u32(s, 0x30) != 0)) {
			IOLog("LV AVE:   slot %u: valid %u seq %u cmd %#x frame %u\n", i, s[0], ave_u32(s, 4), ave_u32(s, 0x30),
			    ave_u32(s, 0x34));
		}
		if (s[0] != 0 && ave_u32(s, 0x30) == cmd && (best == ~0u || ave_u32(s, 4) > best)) {
			best = ave_u32(s, 4);
		}
	}
	return best;
}

static uint32_t
ave_u32(const uint8_t *p, uint32_t off)
{
	uint32_t v;
	memcpy(&v, p + off, 4);
	return v;
}

/* the input struct (bigger than 4 KiB: through a descriptor) from off, n bytes */
static bool
ave_in(IOExternalMethodArguments *args, uint32_t off, void *buf, uint32_t n)
{
	if (args->structureInputDescriptor != NULL) {
		/* the user's memory, not wired: prepare (wire) before reading, complete after */
		IOMemoryDescriptor *md = args->structureInputDescriptor;
		if (off + n > md->getLength() || md->prepare(kIODirectionOut) != kIOReturnSuccess) {
			return false;
		}
		bool ok = md->readBytes(off, buf, n) == n;
		md->complete(kIODirectionOut);
		return ok;
	}
	if (args->structureInput == NULL || off + n > args->structureInputSize) {
		return false;
	}
	memcpy(buf, (const uint8_t *)args->structureInput + off, n);
	return true;
}

static void
ave_surface_line(const char *what, uint32_t id)
{
	SweetSurface *s = id ? sweet_surface_copy(id) : NULL;
	if (s != NULL) {
		uint32_t f = s->pixelFormat;
		LOG("  %s surface %u: %ux%u '%c%c%c%c' planes %u size %u", what, id, s->width, s->height, (f >> 24) & 0xff,
		    (f >> 16) & 0xff, (f >> 8) & 0xff, f & 0xff, s->planeCount, s->allocSize);
		s->release();
	} else if (id != 0) {
		LOG("  %s surface %u: not found", what, id);
	}
}

IOReturn
AppleAVE2UserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
    __unused IOExternalMethodDispatch *dispatch, __unused OSObject *target, __unused void *reference)
{
	uint32_t n = (uint32_t)OSIncrementAtomic(&s_ave_n);
	bool say = n < s_ave_log;
	uint8_t hdr[0x348];
	uint32_t insize = args->structureInputDescriptor != NULL ? (uint32_t)args->structureInputDescriptor->getLength() :
	    args->structureInputSize;
	bzero(hdr, sizeof(hdr));
	(void)ave_in(args, 0, hdr, insize < sizeof(hdr) ? insize : (uint32_t)sizeof(hdr));
	if (args->structureOutput != NULL) {
		bzero(args->structureOutput, args->structureOutputSize);
	}
	if (say) {
		LOG("client %u sel %u by %s: in %u out %u, magic %#x arg %u", fClient, selector, fWho, insize,
		    args->structureOutputSize, ave_u32(hdr, 0), ave_u32(hdr, 0x14));
	}
	switch (selector) {
	case 0: {
		fClient = (uint32_t)OSIncrementAtomic(&s_ave_client) + 1;
		fCodec = ave_u32(hdr, 0x10);
		fMailbox = ave_u32(hdr, 0x14);
		if (args->structureOutput != NULL && args->structureOutputSize >= 8) {
			uint32_t o[2] = { 7, fClient };        /* device ID 7: A11, one core */
			memcpy(args->structureOutput, o, 8);
		}
		if (say) {
			LOG("  create: codec %u (%s), mailbox surface %u", fCodec, fCodec == 1 ? "HEVC" : fCodec == 0 ? "H.264" : "?",
			    fMailbox);
			ave_surface_line("mailbox", fMailbox);
		}
		return kIOReturnSuccess;
	}
	case 2: {
		uint64_t cb, refcon;
		memcpy(&cb, hdr + 0x18, 8);
		memcpy(&refcon, hdr + 0x20, 8);
		fNref = args->asyncReferenceCount < kOSAsyncRef64Count ? args->asyncReferenceCount : kOSAsyncRef64Count;
		memcpy(fRef, args->asyncReference, sizeof(uint64_t) * fNref);
		fCb = cb;
		fRefcon = refcon;
		if (say) {
			LOG("  completion reference (%u words) callback %#llx refcon %#llx", fNref, cb, refcon);
		}
		return kIOReturnSuccess;
	}
	case 3:
	case 4: {
		uint32_t wh[2] = { 0, 0 };
		(void)ave_in(args, 0xaf8, wh, 8);
		uint32_t seq = ave_u32(hdr, 0x94);
		if (say) {
			LOG("  %s: %ux%u, seq %u, parameter sets %u, coded %u %u .., headers %u .., slices %u ..", selector == 3 ?
			    "pre-init" : "init", wh[0], wh[1], seq, ave_u32(hdr, 0x9c), ave_u32(hdr, 0x148), ave_u32(hdr, 0x14c),
			    ave_u32(hdr, 0x198), ave_u32(hdr, 0x1e8));
			ave_surface_line("parameter sets", ave_u32(hdr, 0x9c));
			ave_surface_line("coded 0", ave_u32(hdr, 0x148));
			ave_surface_line("header 0", ave_u32(hdr, 0x198));
			ave_surface_line("slices 0", ave_u32(hdr, 0x1e8));
		}
		/* the slot of this command (pre-init 0x4568, init 0x4567) answered through the completion port */
		SweetSurface *mb;
		uint8_t *s0 = slot(0, &mb);
		if (s0 != NULL) {
			uint32_t q = ave_find(s0, selector == 3 ? 0x4568 : 0x4567, say);
			if (q == ~0u) {
				q = selector == 4 ? seq : ave_u32(hdr, 0x14);
			}
			uint8_t *s = s0 + (q % AVE_SLOTS) * AVE_SLOT;
			if (selector == 4) {
				memcpy(s + 0xcc, hdr + 0x148, 80);      /* coded buffers [20] */
				memcpy(s + 0x11c, hdr + 0x198, 80);     /* coded headers [20] */
				memcpy(s + 0x16c, hdr + 0x1e8, 80);     /* slice headers [20] */
				sweet_dcache_flush((vm_offset_t)s, AVE_SLOT);
			}
			mb->release();
			complete(q, kIOReturnSuccess);
		}
		return kIOReturnSuccess;
	}
	case 7: {
		uint32_t seq = ave_u32(hdr, 0x14), fno = ave_u32(hdr, 0x18);
		SweetSurface *mb;
		uint8_t *s = slot(seq, &mb);
		if (s != NULL) {
			if (say) {
				LOG("  encode: seq %u frame %u: slot valid %u seq %u cmd %#x frame %u input %u", seq, fno, s[0],
				    ave_u32(s, 4), ave_u32(s, 0x30), ave_u32(s, 0x34), ave_u32(s, 0x9c));
				ave_surface_line("input", ave_u32(s, 0x9c));
			}
			mb->release();
		}
		return kIOReturnUnsupported;            /* (stage 1: no encoder yet) */
	}
	case 5:
	case 6:
	case 8: {
		/* stop 0x456b, complete frames 0x456a, reset between passes 0x456c: answered at once */
		static const uint32_t cmds[9] = { 0, 0, 0, 0, 0, 0x456b, 0x456a, 0, 0x456c };
		SweetSurface *mb;
		uint8_t *s0 = slot(0, &mb);
		if (s0 != NULL) {
			uint32_t q = ave_find(s0, cmds[selector], say);
			mb->release();
			complete(q != ~0u ? q : ave_u32(hdr, 0x14), kIOReturnSuccess);
		}
		return kIOReturnSuccess;
	}
	default:
		return kIOReturnSuccess;
	}
}

extern "C" void
lv_ave_start(void)
{
	uint32_t on = 1;
	PE_parse_boot_argn("lv_ave", &on, sizeof(on));
	if (on == 0) {
		return;
	}
	PE_parse_boot_argn("lv_ave_log", &s_ave_log, sizeof(s_ave_log));
	AppleAVE2Driver *svc = OSTypeAlloc(AppleAVE2Driver);
	IOService *root = IOService::getPlatform();
	if (svc == NULL || root == NULL || !svc->init() || !svc->attach(root) || !svc->start(root)) {
		LOG("AppleAVE2Driver did not start");
		OSSafeReleaseNULL(svc);
		return;
	}
	svc->release();
	LOG("AppleAVE2Driver published (stage 1: set-up answered, frames refused)");
}
''')

patch(f'{tree}/iokit/conf/files.arm64', '''iokit/Kernel/arm/LavenderJpeg.cpp                                optional iokitcpp
''', '''iokit/Kernel/arm/LavenderJpeg.cpp                                optional iokitcpp
iokit/Kernel/arm/LavenderAve.cpp                                 optional iokitcpp
''')
patch(f'{tree}/iokit/Kernel/arm/TopazModem.cpp', '''extern "C" void lv_jpeg_start(void);    /* lavender (mk_jpeg.py): LavenderJpeg.cpp */
''', '''extern "C" void lv_jpeg_start(void);    /* lavender (mk_jpeg.py): LavenderJpeg.cpp */
extern "C" void lv_ave_start(void);     /* lavender (mk_ave.py): LavenderAve.cpp */
''')
patch(f'{tree}/iokit/Kernel/arm/TopazModem.cpp', '''			lv_jpeg_start();                        /* LavenderJpeg.cpp (lv_jpeg=0 off, mk_jpeg.py) */
''', '''			lv_jpeg_start();                        /* LavenderJpeg.cpp (lv_jpeg=0 off, mk_jpeg.py) */
			lv_ave_start();                         /* LavenderAve.cpp (lv_ave=0 off, mk_ave.py) */
''')
print('mk_ave: ok')
