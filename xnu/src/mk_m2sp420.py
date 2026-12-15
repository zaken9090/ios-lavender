r"""lavender: the M2S scaler writes 10-bit packed 4:2:0 ('p420' / 'pf20') with the 709 -> P3 conversion (patch 1459).

D22's AVCaptureSession.plist sets displayPipeRequiresPacked10BitPixelFormatForP3Input for the back and front cameras:
the camera's Video and Slo-mo frames (BT.709 primaries) are turned into P3 for the display, and the preview's
"Preview Scaler" (a 90 degree VTPixelRotationSession) writes them as 'p420' (10-bit video range, two planes, three
samples in each 32-bit word, low bits first, two bits unused; 'pf20' the full-range twin). VideoToolbox hands that
to the M2S scaler only when it says it can write the format (IOSurfaceAcceleratorFormatOut2PlanesPacked42010) and
convert colour (kSurfaceAcceleratorCapabilitiesColorManager); without them it fell through to its software rotator,
which cannot change colour space: every preview frame failed (-12219) and the Video / Slo-mo preview stood still a
few seconds after the mode switch (the last frame shown was whatever was there; with autofocus that was often a
frame from the middle of a focus scan).

Now: the two keys are advertised (lv_m2s_p420=0: not). A transfer into a 'p420' / 'pf20' surface is done into an
8-bit picture ('420v' / '420f', same size) from a ring of three in the GPU pool: the usual rotation written straight
through the pool's cacheable view, then in one pass per row pair the 709 -> P3 primaries conversion on Y'CbCr (one
matrix, greys stay as they are; lv_m2s_p3=0: none) and the 10-bit packing (8-bit << 2, full range also the top bits
again) into the destination, also through its cacheable view. The destination names that 8-bit picture as the
surface shown in its place ("lv-show", mk_scanout.py), so the display scans it on VIG1 as before. The ring goes back
to the pool 5 s after the last such transfer (the display keeps a picture it shows until it is replaced).

usage: python mk_m2sp420.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''#include "SweetSurface.h"''', '''#include "SweetSurface.h"
#include <kern/thread_call.h>                       /* lavender (mk_m2sp420.py) */''')

sub('''		m2s_num(c, "kSurfaceAcceleratorCapabilitiesHistogramValues", 256);''',
    '''		m2s_num(c, "kSurfaceAcceleratorCapabilitiesHistogramValues", 256);
		/* lavender (mk_m2sp420.py): 10-bit packed 4:2:0 out ('p420', 'pf20') and colour conversion */
		uint32_t p420 = 1;
		PE_parse_boot_argn("lv_m2s_p420", &p420, sizeof(p420));
		if (p420 != 0) {
			m2s_num(c, "IOSurfaceAcceleratorFormatOut2PlanesPacked42010", 1);
			m2s_num(c, "kSurfaceAcceleratorCapabilitiesColorManager", 1);
		}''')

sub('''static inline int
clamp8(int v)
{
	return v < 0 ? 0 : v > 255 ? 255 : v;
}
''', '''static inline int
clamp8(int v)
{
	return v < 0 ? 0 : v > 255 ? 255 : v;
}

/*
 * lavender (mk_m2sp420.py): 10-bit packed 4:2:0 destinations ('p420' video range, 'pf20' full range) are written
 * through an 8-bit picture ('420v' / '420f') from a ring of three that the display shows in their place.
 */
extern "C" uint64_t topaz_gpu_pool_alloc(uint64_t size, void **va);
extern "C" void topaz_gpu_pool_free(uint64_t pa, uint64_t size);
static uint64_t m2s_us(uint64_t t);
static SweetSurface *s_ring[3];
static uint32_t s_ring_next;
static thread_call_t s_ring_tc;

static bool
m2s_packed(uint32_t f)
{
	return f == 0x70343230u || f == 0x70663230u;    /* 'p420', 'pf20' */
}

/* 5 s without a packed transfer: the ring back to the pool (a picture on screen stays held by the display) */
static void
m2s_ring_idle(thread_call_param_t, thread_call_param_t)
{
	IOLockLock(s_m2s_lock);
	for (int i = 0; i < 3; i++) {
		OSSafeReleaseNULL(s_ring[i]);
	}
	IOLockUnlock(s_m2s_lock);
}

/* the next 8-bit picture of the ring for the packed surface p (retained), named as the one shown for p */
static SweetSurface *
m2s_twin(SweetSurface *p)
{
	uint32_t w = p->width, h = p->height;
	uint32_t fmt = p->pixelFormat == 0x70663230u ? 0x34323066u : 0x34323076u;
	if (w < 2 || h < 2 || (w & 1) || (h & 1) || p->planeCount < 2) {
		return NULL;
	}
	uint32_t i = s_ring_next++ % 3;
	SweetSurface *t = s_ring[i];
	if (t != NULL && (t->width != w || t->height != h || t->pixelFormat != fmt)) {
		OSSafeReleaseNULL(s_ring[i]);
		t = NULL;
	}
	if (t == NULL) {
		uint32_t bpr = (w + 63) & ~63u;
		uint64_t size = ((uint64_t)bpr * h * 3 / 2 + PAGE_MASK) & ~(uint64_t)PAGE_MASK;
		void *va = NULL;
		uint64_t pa = topaz_gpu_pool_alloc(size, &va);
		if (pa == 0) {
			static uint32_t told;
			if (told++ < 4) {
				IOLog("LV M2S: no GPU pool room for a %ux%u picture\\n", w, h);
			}
			return NULL;
		}
		/* (the height of both planes, so the memory covers them; the real height after) */
		t = sweet_surface_create_physical(pa, w, h * 3 / 2, bpr, fmt);
		if (t == NULL) {
			topaz_gpu_pool_free(pa, size);
			return NULL;
		}
		t->height = h;
		t->bytesPerElement = 1;
		t->planeCount = 2;
		t->planes[0] = (struct sweet_surface_plane){ w, h, bpr, 0, bpr * h, 1, 1, 1 };
		t->planes[1] = (struct sweet_surface_plane){ w / 2, h / 2, bpr, bpr * h, bpr * h / 2, 2, 2, 2 };
		t->gpuPool = true;
		t->scanoutPhys = pa;
		t->poolSize = size;
		s_ring[i] = t;
		static uint32_t told;
		if (told++ < 3) {
			const struct sweet_surface_plane *a = &p->planes[0], *b = &p->planes[1];
			IOLog("LV M2S: 8-bit picture %u (%ux%u '%c%c%c%c') for '%c%c%c%c' surfaces: planes %ux%u bpr %u at %u, "
			    "%ux%u bpr %u at %u, alloc %u\\n", t->id, w, h, fmt >> 24, (fmt >> 16) & 0xff, (fmt >> 8) & 0xff, fmt & 0xff,
			    p->pixelFormat >> 24, (p->pixelFormat >> 16) & 0xff, (p->pixelFormat >> 8) & 0xff, p->pixelFormat & 0xff,
			    a->width, a->height, a->bytesPerRow, a->offset, b->width, b->height, b->bytesPerRow, b->offset, p->allocSize);
		}
	}
	if (s_ring_tc == NULL) {
		s_ring_tc = thread_call_allocate(m2s_ring_idle, NULL);
	}
	if (s_ring_tc != NULL) {
		uint64_t dl = 0;
		clock_interval_to_deadline(5, kSecondScale, &dl);
		thread_call_enter_delayed(s_ring_tc, dl);
	}
	t->retain();
	p->showID = t->id;
	return t;
}

/* one row of 8-bit samples as 10-bit, three a word, low bits first */
static inline void
m2s_pack_row(uint32_t *dst, const uint8_t *src, uint32_t n, bool full)
{
	uint32_t x = 0;
	if (full) {
		for (; x + 2 < n; x += 3) {
			uint32_t a = src[x], b = src[x + 1], c = src[x + 2];
			*dst++ = (a << 2 | a >> 6) | (b << 2 | b >> 6) << 10 | (c << 2 | c >> 6) << 20;
		}
	} else {
		for (; x + 2 < n; x += 3) {
			*dst++ = (uint32_t)src[x] << 2 | (uint32_t)src[x + 1] << 12 | (uint32_t)src[x + 2] << 22;
		}
	}
	if (x < n) {
		uint32_t v = 0;
		for (uint32_t q = 0; x + q < n; q++) {
			uint32_t a = src[x + q];
			v |= (full ? (a << 2 | a >> 6) : a << 2) << (10 * q);
		}
		*dst = v;
	}
}

/*
 * The 8-bit picture d: BT.709 primaries -> P3 (D65) on Y'CbCr (BT.709 matrix), 4096ths: Y' += -0.0156 Cb - 0.0291 Cr,
 * Cb' = 0.9116 Cb + 0.0119 Cr, Cr' = -0.0112 Cb + 0.7882 Cr (the linear-light matrix moved to the coded values),
 * and the packed surface p from it, a row pair at a time (still in the cache).
 */
static void
m2s_p3_pack(SweetSurface *p, const struct m2pic *d, bool p3)
{
	uint8_t *pv = p->gpuPool && p->scanoutPhys != 0 ? (uint8_t *)topaz_gpu_pool_cached(p->scanoutPhys) : NULL;
	pv = pv != NULL ? pv : (uint8_t *)p->kernelAddress();
	if (pv == NULL || p->planeCount < 2) {
		return;
	}
	const uint64_t t0 = mach_absolute_time();
	const bool full = p->pixelFormat == 0x70663230u;
	const struct sweet_surface_plane *yp = &d->s->planes[0], *cp = &d->s->planes[1];
	const struct sweet_surface_plane *pyp = &p->planes[0], *pcp = &p->planes[1];
	const uint32_t need = (d->w + 2) / 3 * 4;
	const bool fits = pyp->bytesPerRow >= need && pcp->bytesPerRow >= need &&
	    (uint64_t)pyp->offset + (uint64_t)d->h * pyp->bytesPerRow <= p->allocSize &&
	    (uint64_t)pcp->offset + (uint64_t)(d->h / 2) * pcp->bytesPerRow <= p->allocSize;
	const int ka = d->full ? -64 : -63, kb = d->full ? -119 : -116;         /* video range: luma 219 / chroma 224 */
	const int lo = d->full ? 0 : 16, hi = d->full ? 255 : 235;
	for (uint32_t cy = 0; cy < d->h / 2; cy++) {
		uint8_t *c = d->va + cp->offset + (uint64_t)cy * cp->bytesPerRow;
		uint8_t *y0 = d->va + yp->offset + (uint64_t)(2 * cy) * yp->bytesPerRow, *y1 = y0 + yp->bytesPerRow;
		if (p3) {
			for (uint32_t cx = 0; cx < d->w / 2; cx++) {
				int cb = (int)c[2 * cx] - 128, cr = (int)c[2 * cx + 1] - 128;
				int dl = (ka * cb + kb * cr) >> 12;
				if (dl != 0) {
					for (uint32_t k = 0; k < 2; k++) {
						int a = (int)y0[2 * cx + k] + dl, b = (int)y1[2 * cx + k] + dl;
						y0[2 * cx + k] = (uint8_t)(a < lo ? lo : a > hi ? hi : a);
						y1[2 * cx + k] = (uint8_t)(b < lo ? lo : b > hi ? hi : b);
					}
				}
				c[2 * cx] = (uint8_t)clamp8(128 + ((3734 * cb + 49 * cr) >> 12));
				c[2 * cx + 1] = (uint8_t)clamp8(128 + ((-46 * cb + 3228 * cr) >> 12));
			}
		}
		if (fits) {
			m2s_pack_row((uint32_t *)(void *)(pv + pyp->offset + (uint64_t)(2 * cy) * pyp->bytesPerRow), y0, d->w, full);
			m2s_pack_row((uint32_t *)(void *)(pv + pyp->offset + (uint64_t)(2 * cy + 1) * pyp->bytesPerRow), y1, d->w, full);
			m2s_pack_row((uint32_t *)(void *)(pv + pcp->offset + (uint64_t)cy * pcp->bytesPerRow), c, d->w, full);
		}
	}
	sweet_dcache_flush((vm_offset_t)pv, p->allocSize);
	sweet_surface_touch(p);
	static uint32_t told;
	if (told++ < 6) {
		IOLog("LV M2S: P3 + packing of %ux%u in %llu us (destination %s)\\n", d->w, d->h, m2s_us(mach_absolute_time() - t0),
		    p->gpuPool && p->scanoutPhys != 0 ? "pool, cached view" : "kernel mapping");
	}
}
''')

sub('''	s.kind = m2s_kind(s.s->pixelFormat, &s.full);
	d.kind = m2s_kind(d.s->pixelFormat, &d.full);''', '''	s.kind = m2s_kind(s.s->pixelFormat, &s.full);
	d.kind = m2s_kind(d.s->pixelFormat, &d.full);
	if (m2s_packed(d.s->pixelFormat)) {            /* (mk_m2sp420.py) through the ring's 8-bit picture */
		SweetSurface *t = m2s_twin(d.s);
		if (t != NULL) {
			pk = d.s;
			d.s = t;
			d.kind = M2_YUV420;
			d.full = pk->pixelFormat == 0x70663230u;
		}
	}''')

sub('''	IOReturn r = kIOReturnSuccess;
	uint64_t t0 = mach_absolute_time(), t_in = 0, t_work = 0;''', '''	IOReturn r = kIOReturnSuccess;
	SweetSurface *pk = NULL;                /* (mk_m2sp420.py) the packed 10-bit destination, d its 8-bit picture */
	uint64_t t0 = mach_absolute_time(), t_in = 0, t_work = 0;''')

sub('''		uint8_t *dva = d.va, *cva = NULL;''', '''		uint8_t *dva = d.va, *cva = NULL;
		if (pk != NULL && d.s->scanoutPhys != 0) {      /* (mk_m2sp420.py) the 8-bit picture written in place, cached */
			uint8_t *tv = (uint8_t *)topaz_gpu_pool_cached(d.s->scanoutPhys);
			if (tv != NULL) {
				dva = tv;
				db = tv;
			}
		}''')

sub('''		uint64_t t2 = mach_absolute_time();
		if (d.va != dva) {''', '''		if (pk != NULL) {                       /* (mk_m2sp420.py) */
			static int p3 = -1;
			if (p3 < 0) {
				p3 = 1;
				PE_parse_boot_argn("lv_m2s_p3", &p3, sizeof(p3));
			}
			m2s_p3_pack(pk, &d, p3 != 0);
		}
		uint64_t t2 = mach_absolute_time();
		if (d.va != dva) {''')

sub('''	OSSafeReleaseNULL(s.s);
	OSSafeReleaseNULL(d.s);
	return r;''', '''	OSSafeReleaseNULL(s.s);
	OSSafeReleaseNULL(d.s);
	OSSafeReleaseNULL(pk);                  /* (mk_m2sp420.py) */
	return r;''')

# a 1:1 crop at an even whole-pixel offset (the Video stream's 2304x1296 frames with the 1920x1080 picture inside)
# is moved like a whole surface rather than filtered (~145 ms -> a few ms)
sub('''m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf)
{''', '''m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox = 0, uint32_t oy = 0)
{''')
sub('''		const uint8_t *src = s->va + (pl ? sc->offset : sy->offset);''',
    '''		const uint8_t *src = s->va + (pl ? sc->offset + (uint64_t)(oy / 2) * sbpr + ox : sy->offset + (uint64_t)oy * sbpr + ox);''')
sub('''s.full == d.full && x0 == 0 && y0 == 0 &&
		    w16 == (uint64_t)s.w << 16 && h16 == (uint64_t)s.h << 16 && uw == s.w && uh == s.h &&''',
    '''s.full == d.full && (x0 & 0x1ffff) == 0 && (y0 & 0x1ffff) == 0 &&
		    w16 == (uint64_t)uw << 16 && h16 == (uint64_t)uh << 16 && (x0 >> 16) + uw <= s.w && (y0 >> 16) + uh <= s.h &&''')
sub('''			m2s_move420(&s, &d, rot, tf);''', '''			m2s_move420(&s, &d, rot, tf, x0 >> 16, y0 >> 16);''')

open(path, 'w', newline='\n').write(s)
print('mk_m2sp420: ok')
