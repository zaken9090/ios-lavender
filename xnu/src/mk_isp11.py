"""lavender: H10ISP frame delivery, stage A - a test pattern (patch 1398).

The camera session runs (xnu 1397) but H10ISP's NoDataTimer stops it after 2 s: no frame ever comes back. The
frame path of H10ISP (agent notes, isp-config.md Blocker 9):
- sel 6 (async): n x 0x38-byte entries {+0 callback, +8 refcon, +0x10 IOSurfaceID, +0x14/+0x18/+0x1c pool fields,
  +0x20 pool firmware id}; one sel 6 per pool, buffers rotate by themselves (a returned buffer comes back in a new
  sel 6).
- a frame = one sendAsyncResult64 on the sel 6 reference with ref[1] = entry callback, ref[2] = entry refcon and
  args {frame number, 0, metadata surface id, image surface id}; FrameDone only reads args[2..].
- the metadata buffer header: +4 u64 timestamp (ISP time), +0xc u32 frame number, +0x10 u32 section count (>= 1),
  +0x14 u32 offset of section 0 (0 = absent, defaults).
- sel 13 GetCameraTime: struct out {+0 host time, +8 ISP time}; the same clock for both.

Stage A fills the 420v buffers with a moving test pattern (lv_isp_frames=1, default; 0 = off) at lv_isp_fps
(default 30) to prove the path; the camera's own frames come next. Every sel 6 entry is logged with its surface.

usage: python mk_isp11.py XNU_TREE   (after mk_isp10.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''#include <libkern/OSAtomic.h>
''', '''#include <libkern/OSAtomic.h>
#include <kern/thread_call.h>
#include "SweetSurface.h"
''')

sub('''/* lavender (xnu/src/mk_isp2.py): firmware commands answered like an ISP with lv_isp_ch channels */''',
    '''/*
 * lavender (xnu/src/mk_isp11.py): frame delivery. The buffers H10ISP hands over (sel 6) are kept with the async
 * reference of their call; a thread call makes a frame every 1/lv_isp_fps s: one image (420v / 420f) and one
 * metadata buffer filled and returned in one completion.
 */
struct isp_buf {
	uint64_t cb, refcon;
	uint32_t sid, f14, f18, f1c, pool;
	uint32_t fmt;           /* the surface's pixel format (0: not a picture) */
	uint64_t ref[kOSAsyncRef64Count];
	uint32_t nref;
};
#define ISP_NBUF 64
static struct isp_buf s_isp_buf[ISP_NBUF];
static uint32_t s_isp_nbuf;
static IOLock *s_isp_lock;
static thread_call_t s_isp_tc;
static volatile uint32_t s_isp_run;     /* streaming: sel 58 .. sel 59 */
static uint32_t s_isp_frames = 1;       /* lv_isp_frames: 1 test pattern, 0 off */
static uint32_t s_isp_fps = 30;
static uint32_t s_isp_fno;
static uint32_t s_isp_sent;

extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);

static bool
isp_is_picture(uint32_t f)
{
	return f == 0x34323076 || f == 0x34323066 || f == 0x78343230 || f == 0x78663230;   /* 420v 420f x420 xf20 */
}

static void
isp_arm(void)
{
	uint64_t dl;
	clock_interval_to_deadline(1000 / (s_isp_fps ? s_isp_fps : 30), kMillisecondScale, &dl);
	thread_call_enter_delayed(s_isp_tc, dl);
}

/* a moving pattern: luma bands that move every frame, chroma bands (one memset per row: cheap at 4032x3024) */
static void
isp_fill_pattern(SweetSurface *s, uint32_t fno)
{
	uint8_t *va = (uint8_t *)s->kernelAddress();
	if (va == NULL || s->planeCount < 2) {
		return;
	}
	const struct sweet_surface_plane *y = &s->planes[0], *c = &s->planes[1];
	uint32_t yb = y->width * (y->bytesPerElement ? y->bytesPerElement : 1);
	uint32_t cbw = c->width * (c->bytesPerElement ? c->bytesPerElement : 2);
	for (uint32_t r = 0; r < y->height; r++) {
		memset(va + y->offset + (uint64_t)r * y->bytesPerRow, (int)(16 + ((r + fno * 16) % 256) * 219 / 255),
		    yb < y->bytesPerRow ? yb : y->bytesPerRow);
	}
	for (uint32_t r = 0; r < c->height; r++) {
		memset(va + c->offset + (uint64_t)r * c->bytesPerRow, (int)(64 + (r * 128) / (c->height ? c->height : 1)),
		    cbw < c->bytesPerRow ? cbw : c->bytesPerRow);
	}
	sweet_dcache_flush((vm_offset_t)(va + y->offset), (unsigned)(c->offset + (uint64_t)c->bytesPerRow * c->height - y->offset));
	sweet_surface_touch(s);
}

static IOReturn
isp_send_async(OSAsyncReference64 ref, io_user_reference_t *a, UInt32 n)
{
	return AppleH10CamInUserClient::sendFrame(ref, a, n);
}

static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)
{
	if (!s_isp_run) {
		return;
	}
	IOLockLock(s_isp_lock);
	int img = -1, md = -1;
	for (uint32_t i = 0; i < s_isp_nbuf; i++) {
		if (img < 0 && isp_is_picture(s_isp_buf[i].fmt)) {
			img = (int)i;
		} else if (md < 0 && s_isp_buf[i].fmt == 0) {
			md = (int)i;
		}
	}
	struct isp_buf bi, bm;
	bool go = img >= 0 && md >= 0;
	if (go) {
		bi = s_isp_buf[img];
		bm = s_isp_buf[md];
		/* both leave the queue (H10ISP sends them again in a new sel 6) */
		int hi = img > md ? img : md, lo = img > md ? md : img;
		s_isp_buf[hi] = s_isp_buf[--s_isp_nbuf];
		s_isp_buf[lo] = s_isp_buf[--s_isp_nbuf];
	}
	IOLockUnlock(s_isp_lock);
	if (go) {
		uint32_t fno = ++s_isp_fno;
		uint64_t now = mach_absolute_time();
		SweetSurface *si = sweet_surface_copy(bi.sid), *sm = sweet_surface_copy(bm.sid);
		if (si != NULL) {
			isp_fill_pattern(si, fno);
		}
		uint8_t *m = sm != NULL ? (uint8_t *)sm->kernelAddress() : NULL;
		if (m != NULL) {
			memcpy(m + 4, &now, 8);
			memcpy(m + 0xc, &fno, 4);
			uint32_t one = 1, zero = 0;
			memcpy(m + 0x10, &one, 4);
			memcpy(m + 0x14, &zero, 4);
			sweet_dcache_flush((vm_offset_t)m, 64);
			sweet_surface_touch(sm);
		}
		OSSafeReleaseNULL(si);
		OSSafeReleaseNULL(sm);
		OSAsyncReference64 ref;
		bzero(ref, sizeof(ref));
		memcpy(ref, bi.ref, sizeof(uint64_t) * (bi.nref < kOSAsyncRef64Count ? bi.nref : kOSAsyncRef64Count));
		ref[kIOAsyncCalloutFuncIndex] = (io_user_reference_t)bi.cb;
		ref[kIOAsyncCalloutRefconIndex] = (io_user_reference_t)bi.refcon;
		io_user_reference_t a[4] = { fno, 0, bm.sid, bi.sid };
		IOReturn r = isp_send_async(ref, a, 4);
		if (++s_isp_sent <= 5 || s_isp_sent % 300 == 0) {
			LOG("t=%u frame %u: image %u (pool %u) metadata %u -> %#x", isp_ms(), fno, bi.sid, bi.pool, bm.sid, r);
		}
	}
	isp_arm();
}

static void
isp_take_buffers(const char *who, IOExternalMethodArguments *args)
{
	const uint8_t *in = (const uint8_t *)args->structureInput;
	uint32_t n = in != NULL ? args->structureInputSize / 0x38 : 0;
	if (s_isp_lock == NULL) {
		return;
	}
	for (uint32_t i = 0; i < n; i++) {
		const uint8_t *e = in + i * 0x38;
		struct isp_buf b;
		bzero(&b, sizeof(b));
		memcpy(&b.cb, e, 8);
		memcpy(&b.refcon, e + 8, 8);
		memcpy(&b.sid, e + 0x10, 4);
		memcpy(&b.f14, e + 0x14, 4);
		memcpy(&b.f18, e + 0x18, 4);
		memcpy(&b.f1c, e + 0x1c, 4);
		memcpy(&b.pool, e + 0x20, 4);
		b.nref = args->asyncReferenceCount < kOSAsyncRef64Count ? args->asyncReferenceCount : kOSAsyncRef64Count;
		memcpy(b.ref, args->asyncReference, sizeof(uint64_t) * b.nref);
		SweetSurface *sf = sweet_surface_copy(b.sid);
		uint32_t w = 0, h = 0, size = 0, planes = 0;
		if (sf != NULL) {
			b.fmt = isp_is_picture(sf->pixelFormat) ? sf->pixelFormat : 0;
			w = sf->width;
			h = sf->height;
			size = sf->allocSize;
			planes = sf->planeCount;
			if (s_isp_sent < 3 && i < 2) {
				LOG("buffers by %s: [%u] surface %u %ux%u fmt %#x planes %u size %u fields %u %u %u pool %u", who, i,
				    b.sid, w, h, sf->pixelFormat, planes, size, b.f14, b.f18, b.f1c, b.pool);
			}
			sf->release();
		}
		IOLockLock(s_isp_lock);
		if (s_isp_nbuf < ISP_NBUF) {
			s_isp_buf[s_isp_nbuf++] = b;
		}
		IOLockUnlock(s_isp_lock);
	}
}

static void
isp_stop_frames(void)
{
	s_isp_run = 0;
	if (s_isp_lock != NULL) {
		IOLockLock(s_isp_lock);
		s_isp_nbuf = 0;
		IOLockUnlock(s_isp_lock);
	}
}

/* lavender (xnu/src/mk_isp2.py): firmware commands answered like an ISP with lv_isp_ch channels */''')

# sel 6 / 13 / 58 / 59 handling in externalMethod
sub('''	if (selector == 10 && args->scalarInputCount >= 2) {
		return isp_command(fWho, args->scalarInput[0], args->scalarInput[1]);
	}
	return kIOReturnSuccess;''', '''	if (selector == 10 && args->scalarInputCount >= 2) {
		return isp_command(fWho, args->scalarInput[0], args->scalarInput[1]);
	}
	/* (mk_isp11.py) frames */
	if (selector == 13 && args->structureOutput != NULL && args->structureOutputSize >= 16) {
		uint64_t now = mach_absolute_time();
		memcpy(args->structureOutput, &now, 8);         /* host time */
		memcpy((uint8_t *)args->structureOutput + 8, &now, 8);  /* ISP time: the same clock */
	}
	if (selector == 6 && args->asyncWakePort != MACH_PORT_NULL) {
		isp_take_buffers(fWho, args);
	}
	if (selector == 58 && s_isp_frames != 0 && s_isp_tc != NULL) {
		s_isp_run = 1;
		LOG("t=%u camera started: test-pattern frames at %u fps", isp_ms(), s_isp_fps);
		isp_arm();
	}
	if (selector == 59) {
		isp_stop_frames();
		LOG("t=%u camera stopped after %u frames", isp_ms(), s_isp_sent);
	}
	return kIOReturnSuccess;''')

sub('''IOReturn
AppleH10CamInUserClient::clientClose(void)
{''', '''IOReturn
AppleH10CamInUserClient::clientClose(void)
{
	if (strcmp(fWho, "mediaserverd") == 0) {        /* (mk_isp11.py) no frames to a closed client */
		isp_stop_frames();
	}''')

# the class: sendAsyncResult64 is protected; forward declarations for clientClose (defined before the frame code)
sub('''class AppleH10CamInUserClient : public IOUserClient {
	OSDeclareDefaultStructors(AppleH10CamInUserClient);
''', '''static void isp_stop_frames(void);     /* (mk_isp11.py) */

class AppleH10CamInUserClient : public IOUserClient {
	OSDeclareDefaultStructors(AppleH10CamInUserClient);
public:
	static IOReturn
	sendFrame(OSAsyncReference64 ref, io_user_reference_t *a, UInt32 n)     /* (mk_isp11.py) */
	{
		return sendAsyncResult64(ref, kIOReturnSuccess, a, n);
	}
private:
''')

sub('''	PE_parse_boot_argn("lv_isp_drvlog", &s_isp_drvlog, sizeof(s_isp_drvlog));
''', '''	PE_parse_boot_argn("lv_isp_drvlog", &s_isp_drvlog, sizeof(s_isp_drvlog));
	PE_parse_boot_argn("lv_isp_frames", &s_isp_frames, sizeof(s_isp_frames));
	PE_parse_boot_argn("lv_isp_fps", &s_isp_fps, sizeof(s_isp_fps));
	s_isp_lock = IOLockAlloc();
	s_isp_tc = thread_call_allocate_with_options(isp_frame_tick, NULL, THREAD_CALL_PRIORITY_HIGH, 0);
''')
open(path, 'w', newline='\n').write(s)
print('mk_isp11: ok')
