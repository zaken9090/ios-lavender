r"""lavender: AppleM2ScalerCSCDriver - the scaler / colour converter iOS uses between IOSurfaces (patch 1403).

iOS's IOSurfaceAccelerator.framework opens a service of class AppleM2ScalerCSCDriver (user client type 0) to
scale, crop, rotate and colour-convert one IOSurface into another. The camera's Live Photo node makes an
intermediate JPEG of a frame about three times a second and needs it: without the service each try failed
("IOServiceMatching failed for: AppleM2ScalerCSCDriver", "Could not create intermediate JPEG") and held the
preview back to 3-4 frames a second. AppleJPEG resizes through it too (it reads the capability dictionary).

The service here does the work on the CPU. User-client calls:
  sel 1  transfer, a 0x170-byte request: +0x00 source surface ID, +0x04 destination, +0x08 completion callback,
         +0x10 refcon, +0x18 a third word, +0x20 flags (transform in the low bits, 0x80 nearest filter, 0x400 no
         callback), +0x28..+0x40 source x, y, w, h (16.16), +0x58 destination x, y, w, h (u32); zero sizes = the
         whole surface. With no callback the call returns after the work; with one the result also goes as an
         async completion to the port set with IOConnectSetNotificationPort.
  sel 2, 3  abort (nothing is pending), sel 4 custom filter, 7 statistics: accepted
  sel 5  an ID
  sel 9  histogram: not made
The colour conversion follows the two surfaces' pixel formats: 4:2:0 / 4:2:2 two-plane 8-bit (video or full
range) and 32-bit BGRA, BT.601. Scaling is bilinear (nearest with the nearest-filter flag). Transforms: bit 0
flip left-right, bit 1 flip up-down, bit 2 / 3 / 4 rotate 90 / 180 / 270 (the camera's Live Photo frames come
1504x1128 with "rotate 90" into a 1128x1504 surface). Pool surfaces are write-combined (~90 ns a byte read):
a GPU-pool source (the camera's frames) is read through the pool's cacheable view after an invalidate, any other
source is copied into a cached buffer first and the result written out in one copy (a frame ~0.9 s -> ms),
and the work goes in 64x64 tiles so a rotation stays in the cache. A same-size 4:2:0 -> 4:2:0 transform of whole
surfaces (the camera's) moves bytes without the filter.

Boot-args: lv_m2s=0 no service; lv_m2s_log=N first N requests logged (default 20); lv_m2s_cw=0 "rotate 90"
turns counter-clockwise (default clockwise).
Lines: "LV M2S: transfer N by PROC: surface A WxH 'fmt' (x,y wxh) -> surface B WxH 'fmt' (...) flags F in N us
(moved|filtered; copy in N, work N)".

usage: python mk_m2scaler.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


open(f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp', 'w', newline='\n').write(r'''/*
 * lavender (xnu/src/mk_m2scaler.py): AppleM2ScalerCSCDriver - IOSurface scale / crop / colour conversion on the CPU
 * for IOSurfaceAccelerator.framework (lv_m2s, default 1).
 */
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOPlatformExpert.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <libkern/OSAtomic.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSDictionary.h>
#include "SweetSurface.h"

extern "C" int proc_selfname(char *buf, int size);
extern "C" void lv_m2s_start(void);
extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);
extern "C" void iokit_release_port_send(mach_port_t port);
extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */

#define LOG(fmt, ...)       IOLog("LV M2S: " fmt "\n", ##__VA_ARGS__)

static uint32_t s_m2s_log = 20;
static volatile SInt32 s_m2s_n;
static IOLock *s_m2s_lock;              /* one transfer at a time */
static uint32_t s_m2s_cw = 1;           /* lv_m2s_cw=0: transform "rotate 90" turns counter-clockwise */
static uint8_t *s_m2s_buf[2];           /* cached copies of the source and the destination (under s_m2s_lock) */
static vm_size_t s_m2s_bufsz[2];

static uint8_t *
m2s_scratch(int i, vm_size_t n)
{
	if (n > s_m2s_bufsz[i]) {
		if (s_m2s_buf[i] != NULL) {
			IOFreeData(s_m2s_buf[i], s_m2s_bufsz[i]);
		}
		n = round_page(n);
		s_m2s_buf[i] = (uint8_t *)IOMallocData(n);
		s_m2s_bufsz[i] = s_m2s_buf[i] != NULL ? n : 0;
	}
	return s_m2s_buf[i];
}

class AppleM2ScalerCSCDriver : public IOService {
	OSDeclareDefaultStructors(AppleM2ScalerCSCDriver);
public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(AppleM2ScalerCSCDriver, IOService);

static void
m2s_num(OSDictionary *d, const char *key, uint64_t v)
{
	OSNumber *n = OSNumber::withNumber(v, 32);
	if (n != NULL) {
		d->setObject(key, n);
		n->release();
	}
}

bool
AppleM2ScalerCSCDriver::start(IOService *provider)
{
	if (!IOService::start(provider)) {
		return false;
	}
	setProperty(kIOUserClientClassKey, "AppleM2ScalerCSCDriverUserClient");
	OSDictionary *c = OSDictionary::withCapacity(20);
	if (c != NULL) {
		/* what AppleJPEG's resize plugin asks for (every key must be there) */
		m2s_num(c, "IOSurfaceAcceleratorFilterVerticalTapsCount", 9);
		m2s_num(c, "IOSurfaceAcceleratorFilterHorizontalTapsCount", 9);
		/* and FigM2MController -queryCapabilities (VideoStabilization's affine transform): its init fails without */
		m2s_num(c, "IOSurfaceAcceleratorFilterHorizontalPhasesCount", 16);
		m2s_num(c, "IOSurfaceAcceleratorFilterVerticalPhasesCount", 16);
		m2s_num(c, "IOSurfaceAcceleratorFilterCoefficientsPrePointBits", 2);
		m2s_num(c, "IOSurfaceAcceleratorFilterCoefficientsPostPointBits", 14);
		m2s_num(c, "IOSurfaceAcceleratorFormatIn2Planes420", 1);
		m2s_num(c, "IOSurfaceAcceleratorFormatOut2Planes420", 1);
		m2s_num(c, "IOSurfaceAcceleratorFormatIn2Planes422", 1);
		m2s_num(c, "IOSurfaceAcceleratorFormatOut2Planes422", 1);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMinSourceWidth", 2);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMinSourceHeight", 2);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMaxSourceWidth", 8192);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMaxSourceHeight", 8192);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMinDestWidth", 2);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMinDestHeight", 2);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMaxDestWidth", 8192);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMaxDestHeight", 8192);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMaxHUpscale", 16);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMaxHDownscale", 16);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMaxVUpscale", 16);
		m2s_num(c, "IOSurfaceAcceleratorCapabilitiesMaxVDownscale", 16);
		m2s_num(c, "kSurfaceAcceleratorCapabilitiesHistogramValues", 256);
		setProperty("IOSurfaceAcceleratorCapabilitiesDict", c);
		c->release();
	}
	registerService();
	return true;
}

class AppleM2ScalerCSCDriverUserClient : public IOUserClient {
	OSDeclareDefaultStructors(AppleM2ScalerCSCDriverUserClient);
	char fWho[24];
	mach_port_t fPort;
	task_t fTask;
public:
	bool initWithTask(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties) APPLE_KEXT_OVERRIDE;
	IOReturn clientClose(void) APPLE_KEXT_OVERRIDE;
	IOReturn registerNotificationPort(mach_port_t port, UInt32 type, io_user_reference_t refCon) APPLE_KEXT_OVERRIDE;
	IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
	    IOExternalMethodDispatch *dispatch, OSObject *target, void *reference) APPLE_KEXT_OVERRIDE;
	void done(uint64_t cb, uint64_t refcon, uint64_t word, IOReturn r);
};

OSDefineMetaClassAndStructors(AppleM2ScalerCSCDriverUserClient, IOUserClient);

bool
AppleM2ScalerCSCDriverUserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties)
{
	if (!IOUserClient::initWithTask(owningTask, securityID, type, properties)) {
		return false;
	}
	fTask = owningTask;
	proc_selfname(fWho, sizeof(fWho));
	if ((uint32_t)s_m2s_n < s_m2s_log) {
		LOG("open type %u by %s", (unsigned)type, fWho);
	}
	return true;
}

IOReturn
AppleM2ScalerCSCDriverUserClient::clientClose(void)
{
	if (fPort != MACH_PORT_NULL) {
		iokit_release_port_send(fPort);
		fPort = MACH_PORT_NULL;
	}
	terminate();
	return kIOReturnSuccess;
}

IOReturn
AppleM2ScalerCSCDriverUserClient::registerNotificationPort(mach_port_t port, UInt32, io_user_reference_t)
{
	mach_port_t old = fPort;
	fPort = port;
	if (old != MACH_PORT_NULL) {
		iokit_release_port_send(old);
	}
	return kIOReturnSuccess;
}

void
AppleM2ScalerCSCDriverUserClient::done(uint64_t cb, uint64_t refcon, uint64_t word, IOReturn r)
{
	if (cb == 0 || fPort == MACH_PORT_NULL) {
		return;
	}
	OSAsyncReference64 ref;
	bzero(ref, sizeof(ref));
	setAsyncReference64(ref, fPort, (mach_vm_address_t)cb, (io_user_reference_t)refcon, fTask);
	io_user_reference_t a[1] = { word };
	sendAsyncResult64(ref, r, a, 1);
}

/* the pixel formats handled */
enum { M2_NONE, M2_YUV420, M2_YUV422, M2_BGRA };

struct m2pic {
	SweetSurface *s;
	uint8_t *va;
	int kind;
	bool full;              /* YUV full range */
	uint32_t w, h;
};

static int
m2s_kind(uint32_t f, bool *full)
{
	*full = false;
	switch (f) {
	case 0x34323066: *full = true; return M2_YUV420;        /* '420f' */
	case 0x34323076: return M2_YUV420;                      /* '420v' */
	case 0x34323266: *full = true; return M2_YUV422;        /* '422f' */
	case 0x34323276: return M2_YUV422;                      /* '422v' */
	case 0x42475241: return M2_BGRA;                        /* 'BGRA' */
	default: return M2_NONE;
	}
}

static inline int
clamp8(int v)
{
	return v < 0 ? 0 : v > 255 ? 255 : v;
}

/* one source sample at 16.16 (x, y) as Y Cb Cr (full range) */
static inline void
m2s_fetch(const struct m2pic *p, uint32_t fx, uint32_t fy, bool nearest, int *Y, int *U, int *V)
{
	uint32_t x = fx >> 16, y = fy >> 16;
	if (x >= p->w) {
		x = p->w - 1;
	}
	if (y >= p->h) {
		y = p->h - 1;
	}
	if (p->kind == M2_BGRA) {
		const struct sweet_surface_plane *pl = &p->s->planes[0];
		uint32_t bpr = p->s->planeCount ? pl->bytesPerRow : p->s->bytesPerRow;
		uint32_t off = p->s->planeCount ? pl->offset : p->s->offset;
		const uint8_t *px = p->va + off + (uint64_t)y * bpr + x * 4;
		int B = px[0], G = px[1], R = px[2];
		*Y = (77 * R + 150 * G + 29 * B) >> 8;
		*U = clamp8(128 + ((-43 * R - 85 * G + 128 * B) >> 8));
		*V = clamp8(128 + ((128 * R - 107 * G - 21 * B) >> 8));
		return;
	}
	const struct sweet_surface_plane *yp = &p->s->planes[0], *cp = &p->s->planes[1];
	const uint8_t *yr = p->va + yp->offset + (uint64_t)y * yp->bytesPerRow;
	int yv;
	if (nearest || x + 1 >= p->w || y + 1 >= p->h) {
		yv = yr[x];
	} else {
		int ax = (int)((fx >> 8) & 0xff), ay = (int)((fy >> 8) & 0xff);
		const uint8_t *yr2 = yr + yp->bytesPerRow;
		int top = yr[x] * (256 - ax) + yr[x + 1] * ax, bot = yr2[x] * (256 - ax) + yr2[x + 1] * ax;
		yv = (top * (256 - ay) + bot * ay) >> 16;
	}
	uint32_t cy = p->kind == M2_YUV420 ? y / 2 : y;
	if (cy >= cp->height) {
		cy = cp->height - 1;
	}
	const uint8_t *cr = p->va + cp->offset + (uint64_t)cy * cp->bytesPerRow + (x / 2) * 2;
	int u = cr[0], v = cr[1];
	if (!p->full) {
		yv = clamp8(((yv - 16) * 298) >> 8);
		u = clamp8(128 + (((u - 128) * 292) >> 8));
		v = clamp8(128 + (((v - 128) * 292) >> 8));
	}
	*Y = yv;
	*U = u;
	*V = v;
}

static uint64_t
m2s_us(uint64_t t)
{
	uint64_t ns;
	absolutetime_to_nanoseconds(t, &ns);
	return ns / 1000;
}

/* the place in the unrotated picture (uw x uh) of destination pixel (i, j) of a dw x dh picture */
static inline void
m2s_place(int rot, uint32_t tf, uint32_t dw, uint32_t dh, uint32_t i, uint32_t j, uint32_t *u, uint32_t *v)
{
	uint32_t uw = (rot & 1) ? dh : dw, uh = (rot & 1) ? dw : dh;
	switch (rot) {
	case 1: *u = j; *v = dw - 1 - i; break;                 /* 90 clockwise */
	case 2: *u = dw - 1 - i; *v = dh - 1 - j; break;
	case 3: *u = dh - 1 - j; *v = i; break;
	default: *u = i; *v = j; break;
	}
	if (tf & 1) {
		*u = uw - 1 - *u;
	}
	if (tf & 2) {
		*v = uh - 1 - *v;
	}
}

/* 4:2:0 to 4:2:0 of the same size and range: luma bytes and chroma pairs moved, in 32x32 tiles */
static void
m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf)
{
	const struct sweet_surface_plane *sy = &s->s->planes[0], *sc = &s->s->planes[1];
	const struct sweet_surface_plane *dyp = &d->s->planes[0], *dc = &d->s->planes[1];
	for (int pl = 0; pl < 2; pl++) {
		uint32_t w = pl ? d->w / 2 : d->w, h = pl ? d->h / 2 : d->h;
		uint32_t sbpr = pl ? sc->bytesPerRow : sy->bytesPerRow, dbpr = pl ? dc->bytesPerRow : dyp->bytesPerRow;
		const uint8_t *src = s->va + (pl ? sc->offset : sy->offset);
		uint8_t *dst = d->va + (pl ? dc->offset : dyp->offset);
		for (uint32_t tj = 0; tj < h; tj += 32) {
			for (uint32_t ti = 0; ti < w; ti += 32) {
				for (uint32_t j = tj; j < h && j < tj + 32; j++) {
					uint8_t *row = dst + (uint64_t)j * dbpr;
					/* along a destination row the source moves by a fixed step (any rotation / flip) */
					uint32_t u, v, u1, v1, end = ti + 32 < w ? ti + 32 : w;
					m2s_place(rot, tf, w, h, ti, j, &u, &v);
					m2s_place(rot, tf, w, h, ti + 1 < w ? ti + 1 : ti, j, &u1, &v1);
					int64_t off = (int64_t)v * sbpr + (pl ? 2 * u : u);
					int64_t step = ((int64_t)v1 * sbpr + (pl ? 2 * u1 : u1)) - off;
					if (pl == 0) {
						for (uint32_t i = ti; i < end; i++, off += step) {
							row[i] = src[off];
						}
					} else {
						uint16_t *crow = (uint16_t *)(void *)row;
						for (uint32_t i = ti; i < end; i++, off += step) {
							uint16_t pair;
							memcpy(&pair, src + off, 2);
							crow[i] = pair;
						}
					}
				}
			}
		}
	}
}

static IOReturn
m2s_transfer(const uint8_t *rq, const char *who, uint32_t n)
{
	uint32_t sid, did;
	uint64_t flags, sx, sy, sw, sh;
	uint32_t dr[4];
	memcpy(&sid, rq, 4);
	memcpy(&did, rq + 4, 4);
	memcpy(&flags, rq + 0x20, 8);
	memcpy(&sx, rq + 0x28, 8);
	memcpy(&sy, rq + 0x30, 8);
	memcpy(&sw, rq + 0x38, 8);
	memcpy(&sh, rq + 0x40, 8);
	memcpy(dr, rq + 0x58, 16);
	struct m2pic s = {}, d = {};
	s.s = sweet_surface_copy(sid);
	d.s = sweet_surface_copy(did);
	IOReturn r = kIOReturnSuccess;
	uint64_t t0 = mach_absolute_time(), t_in = 0, t_work = 0;
	const char *path = "-";
	if (s.s == NULL || d.s == NULL) {
		r = kIOReturnBadArgument;
		goto out;
	}
	s.kind = m2s_kind(s.s->pixelFormat, &s.full);
	d.kind = m2s_kind(d.s->pixelFormat, &d.full);
	s.va = (uint8_t *)s.s->kernelAddress();
	d.va = (uint8_t *)d.s->kernelAddress();
	s.w = s.s->width;
	s.h = s.s->height;
	d.w = d.s->width;
	d.h = d.s->height;
	if (s.kind == M2_NONE || d.kind == M2_NONE || s.va == NULL || d.va == NULL || s.w == 0 || s.h == 0 ||
	    (s.kind != M2_BGRA && s.s->planeCount < 2) || (d.kind != M2_BGRA && d.s->planeCount < 2)) {
		r = kIOReturnUnsupported;
		goto out;
	}
	{
		/* rectangles: zero sizes = the whole surface */
		uint32_t x0 = (uint32_t)sx, y0 = (uint32_t)sy;              /* 16.16 */
		uint64_t w16 = sw ? sw : (uint64_t)s.w << 16, h16 = sh ? sh : (uint64_t)s.h << 16;
		uint32_t dx = dr[2] ? dr[0] : 0, dy = dr[3] ? dr[1] : 0, dw = dr[2] ? dr[2] : d.w, dh = dr[3] ? dr[3] : d.h;
		if (dx + dw > d.w) {
			dw = d.w > dx ? d.w - dx : 0;
		}
		if (dy + dh > d.h) {
			dh = d.h > dy ? d.h - dy : 0;
		}
		if (dw == 0 || dh == 0) {
			r = kIOReturnBadArgument;
			goto out;
		}
		bool nearest = (flags & 0x80) != 0;
		/* transform: bit 0 flip left-right, bit 1 flip up-down, then one of bit 2 rotate 90, bit 3 180, bit 4 270 */
		uint32_t tf = (uint32_t)flags & 0x1f;
		int rot = (tf & 4) ? 1 : (tf & 8) ? 2 : (tf & 0x10) ? 3 : 0;
		if (rot & 1 && !s_m2s_cw) {
			rot ^= 2;
		}
		uint32_t uw = (rot & 1) ? dh : dw, uh = (rot & 1) ? dw : dh;      /* the picture before the rotation */
		uint32_t stepx = (uint32_t)(w16 / uw), stepy = (uint32_t)(h16 / uh);
		/* both surfaces through cached copies: pool surfaces are write-combined, a byte read there costs ~90 ns */
		sweet_dcache_flush((vm_offset_t)s.va, s.s->allocSize);         /* whoever wrote it, the CPU reads memory */
		uint8_t *sb = m2s_scratch(0, s.s->allocSize), *db = m2s_scratch(1, d.s->allocSize);
		uint8_t *dva = d.va, *cva = NULL;
		if (s.s->gpuPool && s.s->scanoutPhys != 0 && s.s->memory != NULL && s.s->memory->getLength() < (1ull << 31)) {
			cva = (uint8_t *)topaz_gpu_pool_cached(s.s->scanoutPhys);    /* the GPU pool's cacheable view, invalidated */
			if (cva != NULL) {
				sweet_dcache_flush((vm_offset_t)cva, (unsigned)s.s->memory->getLength());
			}
		}
		if (sb != NULL && db != NULL) {
			if (cva != NULL) {
				s.va = cva;                             /* (the camera's frames come from the pool) */
			} else {
				memcpy(sb, s.va, s.s->allocSize);
				s.va = sb;
			}
			if (dx != 0 || dy != 0 || dw != d.w || dh != d.h) {
				sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
				memcpy(db, d.va, d.s->allocSize);       /* what is outside the rectangle stays */
			}
			d.va = db;
		}
		uint64_t t1 = mach_absolute_time();
		/* the same size, same format, whole surfaces (the camera's rotation): bytes moved, no filter */
		bool plain = s.kind == M2_YUV420 && d.kind == M2_YUV420 && s.full == d.full && x0 == 0 && y0 == 0 &&
		    w16 == (uint64_t)s.w << 16 && h16 == (uint64_t)s.h << 16 && uw == s.w && uh == s.h &&
		    dx == 0 && dy == 0 && dw == d.w && dh == d.h && (s.va == sb || s.va == cva);
		if (plain) {
			m2s_move420(&s, &d, rot, tf);
			dh = 0;                                 /* the loop below has nothing to do */
		}
		/* 64x64 tiles: a rotation walks the source down a column */
		for (uint32_t tj = 0; tj < dh; tj += 64) {
		for (uint32_t ti = 0; ti < dw; ti += 64) {
		for (uint32_t j = tj; j < dh && j < tj + 64; j++) {
			uint32_t y = dy + j;
			uint8_t *yrow = NULL, *crow = NULL, *brow = NULL;
			bool cline = true;
			if (d.kind == M2_BGRA) {
				const struct sweet_surface_plane *pl = &d.s->planes[0];
				uint32_t bpr = d.s->planeCount ? pl->bytesPerRow : d.s->bytesPerRow;
				uint32_t off = d.s->planeCount ? pl->offset : d.s->offset;
				brow = d.va + off + (uint64_t)y * bpr;
			} else {
				const struct sweet_surface_plane *yp = &d.s->planes[0], *cp = &d.s->planes[1];
				yrow = d.va + yp->offset + (uint64_t)y * yp->bytesPerRow;
				cline = d.kind == M2_YUV422 || (y & 1) == 0;
				uint32_t cy = d.kind == M2_YUV420 ? y / 2 : y;
				crow = cy < cp->height ? d.va + cp->offset + (uint64_t)cy * cp->bytesPerRow : NULL;
			}
			for (uint32_t i = ti; i < dw && i < ti + 64; i++) {
				uint32_t u, v;                  /* the place in the unrotated picture */
				m2s_place(rot, tf, dw, dh, i, j, &u, &v);
				uint32_t fx = x0 + u * stepx + stepx / 2, fy = y0 + v * stepy + stepy / 2;
				fx = fx >= 0x8000 ? fx - 0x8000 : 0;
				fy = fy >= 0x8000 ? fy - 0x8000 : 0;
				int Y, U, V;
				m2s_fetch(&s, fx, fy, nearest, &Y, &U, &V);
				uint32_t x = dx + i;
				if (brow != NULL) {
					int cu = U - 128, cv = V - 128;
					uint8_t *px = brow + x * 4;
					px[0] = (uint8_t)clamp8(Y + ((454 * cu) >> 8));
					px[1] = (uint8_t)clamp8(Y - ((88 * cu + 183 * cv) >> 8));
					px[2] = (uint8_t)clamp8(Y + ((359 * cv) >> 8));
					px[3] = 0xff;
					continue;
				}
				if (!d.full) {
					Y = 16 + ((Y * 219) >> 8);
					U = 128 + (((U - 128) * 224) >> 8);
					V = 128 + (((V - 128) * 224) >> 8);
				}
				yrow[x] = (uint8_t)Y;
				if (cline && crow != NULL && (x & 1) == 0) {
					crow[x] = (uint8_t)U;
					crow[x + 1] = (uint8_t)V;
				}
			}
		}
		}
		}
		uint64_t t2 = mach_absolute_time();
		if (d.va != dva) {
			memcpy(dva, d.va, d.s->allocSize);
			d.va = dva;
		}
		sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
		t_in = t1 - t0;
		t_work = t2 - t1;
		path = plain ? (s.va == cva ? "moved, pool view" : "moved") : (s.va == cva ? "filtered, pool view" : "filtered");
		sweet_surface_touch(d.s);
	}
out:
	if (n < s_m2s_log) {
		uint64_t ns;
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		uint32_t sf = s.s ? s.s->pixelFormat : 0, df = d.s ? d.s->pixelFormat : 0;
		LOG("transfer %u by %s: surface %u %ux%u '%c%c%c%c' (%llu,%llu %llux%llu /65536) -> surface %u %ux%u '%c%c%c%c' "
		    "(%u,%u %ux%u) flags %#llx: %#x in %llu us (%s; copy in %llu, work %llu)", n, who, sid, s.s ? s.s->width : 0, s.s ? s.s->height : 0,
		    (sf >> 24) & 0xff, (sf >> 16) & 0xff, (sf >> 8) & 0xff, sf & 0xff, sx, sy, sw, sh, did,
		    d.s ? d.s->width : 0, d.s ? d.s->height : 0, (df >> 24) & 0xff, (df >> 16) & 0xff, (df >> 8) & 0xff, df & 0xff,
		    dr[0], dr[1], dr[2], dr[3], flags, r, ns / 1000, path, m2s_us(t_in), m2s_us(t_work));
	}
	OSSafeReleaseNULL(s.s);
	OSSafeReleaseNULL(d.s);
	return r;
}

IOReturn
AppleM2ScalerCSCDriverUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
    __unused IOExternalMethodDispatch *dispatch, __unused OSObject *target, __unused void *reference)
{
	for (uint32_t i = 0; i < args->scalarOutputCount; i++) {
		args->scalarOutput[i] = 0;
	}
	switch (selector) {
	case 1: {
		const uint8_t *rq = (const uint8_t *)args->structureInput;
		if (rq == NULL || args->structureInputSize < 0x68) {
			return kIOReturnBadArgument;
		}
		uint64_t cb, refcon, word, flags;
		memcpy(&cb, rq + 8, 8);
		memcpy(&refcon, rq + 0x10, 8);
		memcpy(&word, rq + 0x18, 8);
		memcpy(&flags, rq + 0x20, 8);
		uint32_t n = (uint32_t)OSIncrementAtomic(&s_m2s_n);
		IOLockLock(s_m2s_lock);
		IOReturn r = m2s_transfer(rq, fWho, n);
		IOLockUnlock(s_m2s_lock);
		if (!(flags & 0x400)) {
			done(cb, refcon, word, r);
		}
		return r;
	}
	case 5:
		if (args->scalarOutputCount >= 1) {
			args->scalarOutput[0] = 1;
		}
		return kIOReturnSuccess;
	case 9:
		return kIOReturnUnsupported;
	default:
		if ((uint32_t)s_m2s_n < s_m2s_log) {
			LOG("sel %u by %s: accepted", selector, fWho);
		}
		return kIOReturnSuccess;
	}
}

extern "C" void
lv_m2s_start(void)
{
	uint32_t on = 1;
	PE_parse_boot_argn("lv_m2s", &on, sizeof(on));
	if (on == 0) {
		return;
	}
	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));
	PE_parse_boot_argn("lv_m2s_cw", &s_m2s_cw, sizeof(s_m2s_cw));
	s_m2s_lock = IOLockAlloc();
	AppleM2ScalerCSCDriver *svc = OSTypeAlloc(AppleM2ScalerCSCDriver);
	IOService *root = IOService::getPlatform();
	if (svc == NULL || root == NULL || !svc->init() || !svc->attach(root) || !svc->start(root)) {
		LOG("AppleM2ScalerCSCDriver did not start");
		OSSafeReleaseNULL(svc);
		return;
	}
	svc->release();
	LOG("AppleM2ScalerCSCDriver published (CPU scaler)");
}
''')

patch(f'{tree}/iokit/conf/files.arm64', '''iokit/Kernel/arm/LavenderIsp.cpp                                 optional iokitcpp
''', '''iokit/Kernel/arm/LavenderIsp.cpp                                 optional iokitcpp
iokit/Kernel/arm/LavenderM2Scaler.cpp                            optional iokitcpp
''')
patch(f'{tree}/iokit/Kernel/arm/TopazModem.cpp', '''extern "C" void lv_isp_start(void);
''', '''extern "C" void lv_isp_start(void);
extern "C" void lv_m2s_start(void);     /* lavender (mk_m2scaler.py): LavenderM2Scaler.cpp */
''')
patch(f'{tree}/iokit/Kernel/arm/TopazModem.cpp', '''			lv_isp_start();                         /* LavenderIsp.cpp (lv_isp=1, mk_isp1.py) */
''', '''			lv_isp_start();                         /* LavenderIsp.cpp (lv_isp=1, mk_isp1.py) */
			lv_m2s_start();                         /* LavenderM2Scaler.cpp (lv_m2s=0 off, mk_m2scaler.py) */
''')
print('mk_m2scaler: ok')
