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
8-bit twin ('420v' / '420f', same size, from the GPU pool, kept per destination): the usual rotation, then the
709 -> P3 primaries conversion on Y'CbCr (one matrix: greys stay as they are; lv_m2s_p3=0: none), then the 10-bit
packing (8-bit << 2, full range also the top bits again) into the destination. The destination names the twin as
the surface shown in its place ("lv-show", mk_scanout.py), so the display scans the 8-bit twin on VIG1 as before.
Twins of destinations that are gone are let go at the next new twin.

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
 * through an 8-bit twin ('420v' / '420f') the display shows in their place.
 */
extern "C" uint64_t topaz_gpu_pool_alloc(uint64_t size, void **va);
extern "C" void topaz_gpu_pool_free(uint64_t pa, uint64_t size);
static struct { uint32_t pid; SweetSurface *t; } s_twins[32];

static bool
m2s_packed(uint32_t f)
{
	return f == 0x70343230u || f == 0x70663230u;    /* 'p420', 'pf20' */
}

/* the retained 8-bit twin of the packed surface p, made on first use */
static SweetSurface *
m2s_twin(SweetSurface *p)
{
	uint32_t w = p->width, h = p->height;
	uint32_t fmt = p->pixelFormat == 0x70663230u ? 0x34323066u : 0x34323076u;
	if (w < 2 || h < 2 || (w & 1) || (h & 1) || p->planeCount < 2) {
		return NULL;
	}
	int freeslot = -1;
	for (int i = 0; i < 32; i++) {
		SweetSurface *t = s_twins[i].t;
		if (t != NULL && s_twins[i].pid == p->id) {
			if (t->width == w && t->height == h && t->pixelFormat == fmt) {
				t->retain();
				p->showID = t->id;
				return t;
			}
			t->release();
			s_twins[i].t = NULL;
		}
	}
	for (int i = 0; i < 32; i++) {          /* twins of surfaces that are gone */
		if (s_twins[i].t != NULL) {
			SweetSurface *q = sweet_surface_copy(s_twins[i].pid);
			if (q == NULL) {
				s_twins[i].t->release();
				s_twins[i].t = NULL;
			} else {
				q->release();
			}
		}
		if (s_twins[i].t == NULL && freeslot < 0) {
			freeslot = i;
		}
	}
	if (freeslot < 0) {
		return NULL;
	}
	uint32_t bpr = (w + 63) & ~63u;
	uint64_t size = ((uint64_t)bpr * h * 3 / 2 + PAGE_MASK) & ~(uint64_t)PAGE_MASK;
	void *va = NULL;
	uint64_t pa = topaz_gpu_pool_alloc(size, &va);
	if (pa == 0) {
		return NULL;
	}
	/* (the height of both planes, so the memory covers them; the real height after) */
	SweetSurface *t = sweet_surface_create_physical(pa, w, h * 3 / 2, bpr, fmt);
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
	s_twins[freeslot].pid = p->id;
	s_twins[freeslot].t = t;
	t->retain();
	p->showID = t->id;
	static uint32_t told;
	if (told++ < 4) {
		const struct sweet_surface_plane *a = &p->planes[0], *b = &p->planes[1];
		IOLog("LV M2S: twin %u (%ux%u '%c%c%c%c') for surface %u '%c%c%c%c': planes %ux%u bpr %u at %u, %ux%u bpr %u at %u, "
		    "alloc %u\\n", t->id, w, h, fmt >> 24, (fmt >> 16) & 0xff, (fmt >> 8) & 0xff, fmt & 0xff, p->id,
		    p->pixelFormat >> 24, (p->pixelFormat >> 16) & 0xff, (p->pixelFormat >> 8) & 0xff, p->pixelFormat & 0xff,
		    a->width, a->height, a->bytesPerRow, a->offset, b->width, b->height, b->bytesPerRow, b->offset, p->allocSize);
	}
	return t;
}

/*
 * BT.709 primaries -> P3 (D65) on Y'CbCr (BT.709 matrix), 4096ths: Y' += -0.0156 Cb - 0.0291 Cr,
 * Cb' = 0.9116 Cb + 0.0119 Cr, Cr' = -0.0112 Cb + 0.7882 Cr (the linear-light matrix moved to the coded values).
 */
static void
m2s_709_to_p3(const struct m2pic *d)
{
	const struct sweet_surface_plane *yp = &d->s->planes[0], *cp = &d->s->planes[1];
	const int ka = d->full ? -64 : -63, kb = d->full ? -119 : -116;         /* video range: luma 219 / chroma 224 */
	const int lo = d->full ? 0 : 16, hi = d->full ? 255 : 235;
	for (uint32_t cy = 0; cy < d->h / 2; cy++) {
		uint8_t *c = d->va + cp->offset + (uint64_t)cy * cp->bytesPerRow;
		uint8_t *y0 = d->va + yp->offset + (uint64_t)(2 * cy) * yp->bytesPerRow, *y1 = y0 + yp->bytesPerRow;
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
}

/* the 8-bit twin d into the packed surface p: three 10-bit samples a word, low bits first */
static void
m2s_pack10(SweetSurface *p, const struct m2pic *d)
{
	/* the GPU pool's cacheable view when it has one (its kernel mapping is uncached: ~90 ms a frame), cleaned after */
	uint8_t *pv = p->gpuPool && p->scanoutPhys != 0 ? (uint8_t *)topaz_gpu_pool_cached(p->scanoutPhys) : NULL;
	pv = pv != NULL ? pv : (uint8_t *)p->kernelAddress();
	if (pv == NULL || p->planeCount < 2) {
		return;
	}
	const bool full = p->pixelFormat == 0x70663230u;
	for (int k = 0; k < 2; k++) {
		const struct sweet_surface_plane *pl = &p->planes[k], *tl = &d->s->planes[k];
		const uint32_t n = d->w, rows = k == 0 ? d->h : d->h / 2;      /* samples a row: Y, or Cb Cr pairs */
		if (pl->bytesPerRow < (n + 2) / 3 * 4) {
			return;
		}
		for (uint32_t r = 0; r < rows; r++) {
			if ((uint64_t)pl->offset + (uint64_t)(r + 1) * pl->bytesPerRow > p->allocSize) {
				break;
			}
			const uint8_t *src = d->va + tl->offset + (uint64_t)r * tl->bytesPerRow;
			uint32_t *dst = (uint32_t *)(void *)(pv + pl->offset + (uint64_t)r * pl->bytesPerRow);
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
	}
	sweet_dcache_flush((vm_offset_t)pv, p->allocSize);
	sweet_surface_touch(p);
}
''')

sub('''	s.kind = m2s_kind(s.s->pixelFormat, &s.full);
	d.kind = m2s_kind(d.s->pixelFormat, &d.full);''', '''	s.kind = m2s_kind(s.s->pixelFormat, &s.full);
	d.kind = m2s_kind(d.s->pixelFormat, &d.full);
	if (m2s_packed(d.s->pixelFormat)) {            /* (mk_m2sp420.py) through the 8-bit twin */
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
	SweetSurface *pk = NULL;                /* (mk_m2sp420.py) the packed 10-bit destination, d its 8-bit twin */
	uint64_t t0 = mach_absolute_time(), t_in = 0, t_work = 0;''')

sub('''		uint8_t *dva = d.va, *cva = NULL;''', '''		uint8_t *dva = d.va, *cva = NULL;
		if (pk != NULL && d.s->scanoutPhys != 0) {      /* (mk_m2sp420.py) the twin through the pool's cacheable view */
			uint8_t *tv = (uint8_t *)topaz_gpu_pool_cached(d.s->scanoutPhys);
			dva = tv != NULL ? tv : dva;
		}''')

sub('''		uint64_t t2 = mach_absolute_time();
		if (d.va != dva) {''', '''		if (pk != NULL) {                       /* (mk_m2sp420.py) */
			static int p3 = -1;
			if (p3 < 0) {
				p3 = 1;
				PE_parse_boot_argn("lv_m2s_p3", &p3, sizeof(p3));
			}
			if (p3 != 0) {
				m2s_709_to_p3(&d);
			}
			m2s_pack10(pk, &d);
		}
		uint64_t t2 = mach_absolute_time();
		if (d.va != dva) {''')

sub('''	OSSafeReleaseNULL(s.s);
	OSSafeReleaseNULL(d.s);
	return r;''', '''	OSSafeReleaseNULL(s.s);
	OSSafeReleaseNULL(d.s);
	OSSafeReleaseNULL(pk);                  /* (mk_m2sp420.py) */
	return r;''')

open(path, 'w', newline='\n').write(s)
print('mk_m2sp420: ok')
