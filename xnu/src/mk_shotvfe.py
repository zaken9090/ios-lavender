"""lavender: the 12 megapixel photo and the HDR series converted by the hardware ISP.

The raw frame of the sensor's 4000x3000 mode went to memory and the CPU made the picture. Now VFE0's pixel path, set up for that
mode while the sensor stands between its modes, writes the picture itself: the same black level, lens shading, hot pixels,
demosaic, colours and tones as the preview. It takes two pixels a clock: the preview's 300 MHz are enough.

Luma (12 MB) goes where the raw frame went, into the 16 MB below iOS's RAM; chroma (6 MB) into the preview's first picture buffer,
which is larger for it: the preview stands then. The demosaic keeps the last 8 lines and the last one written is not good: 3984 x 2988
of the picture are enlarged to iOS's 4032 x 3024. The noise reduction follows as before.

boot-arg: lv_shot_vfe=0: raw and the CPU, as before.

usage: python mk_shotvfe.py XNU_TREE (after mk_darkfade.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:90])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/bsd/dev/sweet_cam.c', [
    ('''static uint32_t vf_en = 1;                      /* lv_vfe_pix */
''', '''#define VF_BUF0         (4000u * 3000u / 2u + VF_GAP)   /* lavender (mk_shotvfe.py): the first one takes a photo's chroma too */
static uint32_t vf_en = 1;                      /* lv_vfe_pix */
static bool vf_shot;                            /* (mk_shotvfe.py) the path is set up for the photo */
static uint64_t sh_pa(void);
'''),
    ('''	static const uint32_t front[11] = { 0x0b3c0000, 0x00410041,''', '''	static const uint32_t shot[11] = { 0x0b3c0000, 0x007f007f, 0xd000000f, 0x1000000f, 0, 0, 0, 0x20000000, 0x11002007, 0, 0 };
	static const uint32_t front[11] = { 0x0b3c0000, 0x00410041,'''),
    ('''	const int32_t cell = cam_front ? 66 : 64, ox = cam_front ? 0 : 12, oy = cam_front ? 4 : 9;
''', '''	const int32_t cell = vf_shot ? 128 : cam_front ? 66 : 64, ox = vf_shot ? 24 : cam_front ? 0 : 12, oy = vf_shot ? 18 : cam_front ? 4 : 9;
'''),
    ('''		wr(cr_vfe, 0x6bc + 4 * i, cam_front ? front[i] : rear[i]);
''', '''		wr(cr_vfe, 0x6bc + 4 * i, vf_shot ? shot[i] : cam_front ? front[i] : rear[i]);
'''),
    ('''	const uint32_t w = vf_want_w, h = vf_want_h, cx = vf_want_x & ~1u, cy = vf_want_y & ~1u;
	const uint32_t cw = vf_want_cw & ~1u, ch = vf_want_ch & ~1u;
	vf_gen = vf_want_gen;
	if (w < 64 ||''', '''	/* (mk_shotvfe.py) the photo: the whole frame 1:1, without the lines the demosaic keeps */
	const uint32_t w = vf_shot ? cr_w : vf_want_w, h = vf_shot ? cr_h - 8 : vf_want_h;
	const uint32_t cx = vf_shot ? 0 : vf_want_x & ~1u, cy = vf_shot ? 0 : vf_want_y & ~1u;
	const uint32_t cw = vf_shot ? cr_w : vf_want_cw & ~1u, ch = vf_shot ? cr_h : vf_want_ch & ~1u;
	vf_gen = vf_want_gen;
	if (!vf_shot) {
	if (w < 64 ||'''),
    ('''			uint64_t pa = topaz_gpu_pool_alloc(VF_BUF, &va);
''', '''			uint64_t pa = topaz_gpu_pool_alloc(i == 0 ? VF_BUF0 : VF_BUF, &va);
'''),
    ('''	vf_w = w;
	vf_h = h;
	vf_lsc_cx = cx; ''', '''	}
	vf_w = w;
	vf_h = h;
	vf_lsc_cx = cx; '''),
    ('''	vf_convert(vf_want_full);
''', '''	vf_convert(vf_shot || vf_want_full);
'''),
    ('''	vf_wm(2, vf_pa[0], w, h, 0x0300017f);
	vf_wm(3, vf_pa[0] + lv_cam_vfe_chroma(w, h), w, h / 2, 0x048000ff);
''', '''	if (vf_shot) {
		vf_wm(2, sh_pa(), w, h, 0x0300024c);
		vf_wm(3, vf_pa[0], w, h / 2, 0x05500155);
		wr(cr_vfe, 0x0c4 + 0x2c * 2, 1);                /* the first frame of the stream already */
		wr(cr_vfe, 0x0c4 + 0x2c * 3, 1);
	} else {
		vf_wm(2, vf_pa[0], w, h, 0x0300017f);
		vf_wm(3, vf_pa[0] + lv_cam_vfe_chroma(w, h), w, h / 2, 0x048000ff);
	}
'''),
    ('''static uint32_t sh_n;
''', '''static uint32_t sh_n;
static volatile uint64_t sh_chroma;     /* (mk_shotvfe.py) the photo is a picture: its chroma; luma at sh_pa() */
static volatile uint32_t sh_want_yuv;
'''),
    ('''	const bool known = sh_w == 4000 && sh_h == 3000 && cam_mode_load(0);
''', '''	const uint32_t keep_w = cr_w, keep_h = cr_h;
	const bool known = sh_w == 4000 && sh_h == 3000 && cam_mode_load(0);
	const bool yuv = known && sh_want_yuv && vf_en && vf_pa[0] != 0;         /* (mk_shotvfe.py) */
	sh_chroma = yuv ? vf_pa[0] : 0;
	if (yuv) {
		cr_w = sh_w;
		cr_h = sh_h;
	}
'''),
    ('''		wr(cr_vfe, 0x0c4, skip == 0 ? 0xffffffffu : 0);
		(void)sh_mark(pa, sh_stride * sh_h, true);
		cam_wm0(pa);
		cam_irq_clear();
''', '''		wr(cr_vfe, 0x0c4, skip == 0 && !yuv ? 0xffffffffu : 0);
		(void)sh_mark(pa, sh_stride * sh_h, true);
		cam_wm0(pa);
		if (yuv) {                      /* (mk_shotvfe.py) */
			skip = 0;
			vf_shot = true;
			vf_start();
			vf_first = 0;
		}
		cam_irq_clear();
'''),
    ('''		uint32_t phase = skip == 0, sofs = 0, need = skip, idle = 0;
''', '''		uint32_t phase = skip == 0, sofs = 0, need = skip, idle = 0, planes = 0;
'''),
    ('''			ovf += (s1 >> 9) & 1;
			if (phase == 2 && ((s0 >> 8) & 1)) {    /* the frame is there */
				if (ovf != 0) {
					break;
				}
''', '''			ovf += (s1 >> 9) & 1;
			planes |= (s0 >> 10) & 3;               /* (mk_shotvfe.py) Y, CbCr written */
			if (phase == 2 && (yuv ? planes == 3 : (s0 >> 8) & 1)) {    /* the frame is there */
				planes = 0;
				if (ovf != 0) {
					break;
				}
'''),
    ('''				if (sh_mark(pa, sh_stride * sh_h, false)) {
					lost++; ''', '''				if (!yuv && sh_mark(pa, sh_stride * sh_h, false)) {
					lost++; '''),
    ('''			if (s1 & (1u << 29)) {
				sofs++;
				if (phase == 1) {                /* it is being written now; the ones after it are not */
					wr(cr_vfe, 0x0c4, 0);
					wr(cr_vfe, 0x4ac, 2);
					phase = 2;
				} else if (phase == 0 && sofs >= need && sh_state == 2) {
					(void)sh_mark(pa, sh_stride * sh_h, true);
					wr(cr_vfe, 0x0c4, 0xffffffffu);
					wr(cr_vfe, 0x4ac, 2);
					phase = 1;
				}
			}
''', '''			if (yuv ? s0 & 1u : s1 & (1u << 29)) {
				const bool on = phase == 0 && sofs + 1 >= need && sh_state == 2;
				sofs++;
				if (phase == 1 || on) {
					if (on && !yuv) {
						(void)sh_mark(pa, sh_stride * sh_h, true);
					}
					if (yuv) {              /* (mk_shotvfe.py) */
						wr(cr_vfe, 0x0c4 + 0x2c * 2, on);
						wr(cr_vfe, 0x0c4 + 0x2c * 3, on);
						wr(cr_vfe, 0x4ac, 1);
					} else {
						wr(cr_vfe, 0x0c4, on ? 0xffffffffu : 0);
						wr(cr_vfe, 0x4ac, 2);
					}
					/* 1: the next frame is written; 2: it is being written now, the ones after it are not */
					phase = on ? 1 : 2;
					planes = 0;
				}
			}
'''),
    ('''		bad += cam_write_table(&cam_stop, "stop");
		cam_quiet(60);
	}
	t2 = mach_absolute_time();
''', '''		bad += cam_write_table(&cam_stop, "stop");
		cam_quiet(60);
	}
	cr_w = keep_w;                          /* (mk_shotvfe.py) */
	cr_h = keep_h;
	if (vf_shot) {
		vf_empty = true;
		vf_stop();
		vf_empty = false;
		vf_shot = false;
		vf_gen = ~vf_want_gen;
	}
	t2 = mach_absolute_time();
'''),
    ('''/* asks for n frames, ev[] their exposure against''', '''/* (mk_shotvfe.py) before lv_cam_shot: the photo as a picture, if it can be; after it: where its chroma is, 0: a raw frame */
void lv_cam_shot_yuv(uint32_t on);
void
lv_cam_shot_yuv(uint32_t on)
{
	sh_want_yuv = on;
}

uint64_t lv_cam_shot_chroma(void);
uint64_t
lv_cam_shot_chroma(void)
{
	return sh_chroma;
}

/* asks for n frames, ev[] their exposure against'''),
])
edit('/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''	const uint8_t *raw;             /* NULL: none */
	uint32_t w, h, stride;
} s_shot;
''', '''	const uint8_t *raw;             /* NULL: none */
	uint32_t w, h, stride;
	const uint8_t *c;               /* (mk_shotvfe.py) not NULL: raw is a picture's luma, this its chroma, w bytes a line */
} s_shot;
extern "C" void lv_cam_shot_yuv(uint32_t on);
extern "C" uint64_t lv_cam_shot_chroma(void);
static void isp_colours(bool front, bool full);
extern "C" void lv_cam_vfe_colour(const int32_t m[9], uint32_t wr, uint32_t wb, uint32_t dg);
'''),
    ('''	uint64_t pa = 0;
	s_shot.raw = NULL;
	if (n == 1 &&''', '''	uint64_t pa = 0;
	static int vfe = -1;                    /* (mk_shotvfe.py) */
	if (vfe < 0) {
		vfe = 1;
		(void)PE_parse_boot_argn("lv_shot_vfe", &vfe, sizeof(vfe));
	}
	if (n != 0) {
		lv_cam_shot_yuv(vfe != 0 && picture);
		if (vfe != 0 && picture) {
			isp_colours(false, true);
			lv_cam_vfe_colour(s_isp_m, s_cam_wb_r, s_cam_wb_b, s_cam_dg);
		}
	}
	s_shot.raw = NULL;
	s_shot.c = NULL;
	if (n == 1 &&'''),
    ('''isp_shot_take(uint32_t w, uint32_t h, uint32_t n, const int32_t *ev)
''', '''isp_shot_take(uint32_t w, uint32_t h, uint32_t n, const int32_t *ev, bool picture)
'''),
    ('''	sweet_dcache_flush((vm_offset_t)mva, s_shot.stride * s_shot.h);
	s_shot.raw = mva;
}
''', '''	const uint64_t cpa = lv_cam_shot_chroma();      /* (mk_shotvfe.py) */
	if (cpa != 0) {
		static uint64_t mcpa;
		static const uint8_t *mcva;
		if (mcva == NULL) {
			IOMemoryDescriptor *md = IOMemoryDescriptor::withAddressRange(cpa, 4000u * 3000u / 2u,
			    kIODirectionInOut | (kIOCopybackCache << kIOMemoryBufferCacheShift), TASK_NULL);
			IOMemoryMap *map = md != NULL ? md->map(kIOMapCopybackCache) : NULL;
			if (map != NULL) {
				mcva = (const uint8_t *)map->getVirtualAddress();       /* (kept for good, with md) */
				mcpa = cpa;
			} else {
				OSSafeReleaseNULL(md);
			}
		}
		if (mcva == NULL || mcpa != cpa) {
			lv_cam_shot_done();
			return;
		}
		sweet_dcache_flush((vm_offset_t)mva, s_shot.w * s_shot.h);
		sweet_dcache_flush((vm_offset_t)mcva, s_shot.w * s_shot.h / 2);
		s_shot.c = mcva;
		s_shot.raw = mva;
		return;
	}
	sweet_dcache_flush((vm_offset_t)mva, s_shot.stride * s_shot.h);
	s_shot.raw = mva;
}
'''),
    ('''static void
isp_vfe_copy(uint8_t *va,''', '''/* lavender (mk_shotvfe.py): the hardware ISP's photo into the surface */
extern "C" bool lv_neon_fit(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8]);
static bool
isp_shot_picture(SweetSurface *s)
{
	uint8_t *va = (uint8_t *)s->kernelAddress();
	if (va == NULL || s->planeCount < 2 || s->pixelFormat != 0x34323066u) {
		return false;
	}
	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	const uint32_t W = yp->width & ~15u, H = yp->height & ~1u;
	/* without the demosaic's last lines (and the garbage one): as much less of the width, from both sides */
	const uint32_t sh = s_shot.h - 12, sw = (sh * 4 / 3) & ~15u, x0 = ((s_shot.w - sw) / 2) & ~1u;
	const uint32_t g[8] = { s_shot.w, s_shot.w, sw, sh, yp->bytesPerRow, cp->bytesPerRow, W, H };
	const uint64_t t0 = mach_absolute_time();
	if (!lv_neon_fit(s_shot.raw + x0, s_shot.c + x0, va + yp->offset, va + cp->offset, g)) {
		LOG("shot: the picture %ux%u to %ux%u: FAILED", sw, sh, W, H);
		return false;
	}
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	LOG("shot: a picture of the hardware ISP, %ux%u to %ux%u in %llu us", sw, sh, W, H, ns / 1000);
	if (!s_series.on) {
		isp_shot_clean(va, yp, cp, W, H, s_cam_dg);
	}
	sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	sweet_surface_touch(s);
	return true;
}

static void
isp_vfe_copy(uint8_t *va,'''),
    ('''				isp_shot_take(w, h, first ? s_series.of : 0, s_series.ev);
''', '''				isp_shot_take(w, h, first ? s_series.of : 0, s_series.ev, si->pixelFormat == 0x34323066u);
'''),
    ('''			isp_shot_take(w, h, 1, &even);  /* (mk_shot12.py) */
''', '''			isp_shot_take(w, h, 1, &even, si->pixelFormat == 0x34323066u);  /* (mk_shot12.py) */
'''),
    ('''		if ((s_isp_frames == 2 ? isp_fill_camera(si) : -1) < 0) {
			isp_fill_pattern(si, fno);
		}
		if (s_shot.raw != NULL) {
''', '''		const bool held = s_shot.raw != NULL;   /* (mk_shotvfe.py) */
		bool done = false;
		if (held && s_shot.c != NULL) {
			done = isp_shot_picture(si);
			s_shot.raw = done ? s_shot.raw : NULL;
		}
		if (!done && (s_isp_frames == 2 ? isp_fill_camera(si) : -1) < 0) {
			isp_fill_pattern(si, fno);
		}
		if (held) {
'''),
])
print('mk_shotvfe: ok')
