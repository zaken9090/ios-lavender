"""lavender: photos through the CPP's noise reduction.

A still (4032x3024 back, 3088x2320 front) is larger than the sensor's picture (2000x1500, 2112x1568). Enlarged first, the
noise is larger than the filter's finest scales. So the CPU makes the picture at the sensor's size into one of the CPP's
two buffers (demosaic, colour, the front camera's turn), the CPP cleans it into the other, and the CPU enlarges that into
the surface. The CPU's own colour noise filter stays off then. Not cleaned in time: the picture as it is.

At the sensor's size the colour noise is larger than in the preview, whose picture the VFE made smaller, and the blue one the
largest (the white balance's gain); the luma noise is smaller (the demosaic averages), and iOS filters a photo's luma itself
afterwards. So a still has its own widths.

boot-args: lv_cpp_still=0: a still by the CPU alone, as before; lv_cpp_sty, lv_cpp_stb, lv_cpp_str: a still's Y, Cb and Cr
widths, percent of the preview's.

usage: python mk_cppstill.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


I = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
C = f'{tree}/bsd/dev/sweet_cam.c'

patch(C, 'uint32_t wy, uint32_t wc, uint32_t ky, uint32_t kc)', 'uint32_t wy, const uint32_t wc[2], uint32_t ky, uint32_t kc)')
patch(C, """	cp_nr(m + 475, wc, kc);
	cp_nr(m + 555, wc, kc);""", """	cp_nr(m + 475, wc[0], kc);
	cp_nr(m + 555, wc[1], kc);""")
patch(C, """const uint32_t wy = MAX(MIN(cp_y * g / 16, 400), 1), wc = MAX(MIN(cp_c * g / 16, 800), 1);""",
    """const uint32_t wy = MAX(MIN(cp_y * g / 16 * cp_pct[0] / 100, 400), 1);
		const uint32_t wc[2] = { MAX(MIN(cp_c * g / 16 * cp_pct[1] / 100, 2000), 1),
			                 MAX(MIN(cp_c * g / 16 * cp_pct[2] / 100, 2000), 1) };""")
patch(C, "cp_cur[3] = wc;", "cp_cur[3] = wc[0];")
patch(C, """bool lv_cam_cpp_begin(const uint64_t pl[4],""", """static uint32_t cp_pct[3] = { 100, 100, 100 };

/* (mk_cppstill.py) the widths of the frames that follow: Y, Cb, Cr, percent */
void lv_cam_cpp_strength(uint32_t y, uint32_t cb, uint32_t cr);
void
lv_cam_cpp_strength(uint32_t y, uint32_t cb, uint32_t cr)
{
	cp_pct[0] = y;
	cp_pct[1] = cb;
	cp_pct[2] = cr;
}

bool lv_cam_cpp_begin(const uint64_t pl[4],""")
patch(I, 'extern "C" bool lv_cam_cpp_end(void);', 'extern "C" bool lv_cam_cpp_end(void);\nextern "C" void lv_cam_cpp_strength(uint32_t y, uint32_t cb, uint32_t cr);        /* (mk_cppstill.py) */')

patch(I, '#define ISP_CPP_BUF     (3584u << 10)', '#define ISP_CPP_BUF     (5u << 20)      /* (mk_cppstill.py) the front sensor whole: 2112 x 1568 */')
patch(I, '''	static bool bufs;
	if (!bufs && lv_cam_cpp_enabled()) {    /* at the first frame, while the pool has room */
		bufs = true;
		for (unsigned i = 0; i < 2; i++) {
			void *v = NULL;
			s_cpp_pa[i] = topaz_gpu_pool_alloc(ISP_CPP_BUF, &v);
			s_cpp_va[i] = s_cpp_pa[i] != 0 ? (const uint8_t *)topaz_gpu_pool_cached(s_cpp_pa[i]) : NULL;
		}
	}
''', '''	isp_cpp_bufs();
''')
patch(I, '''static void
isp_vfe_copy(uint8_t *va,''', '''/* the CPP's buffers: at the first frame, while the pool has room */
static void
isp_cpp_bufs(void)
{
	static bool bufs;
	if (!bufs && lv_cam_cpp_enabled()) {
		bufs = true;
		for (unsigned i = 0; i < 2; i++) {
			void *v = NULL;
			s_cpp_pa[i] = topaz_gpu_pool_alloc(ISP_CPP_BUF, &v);
			s_cpp_va[i] = s_cpp_pa[i] != 0 ? (const uint8_t *)topaz_gpu_pool_cached(s_cpp_pa[i]) : NULL;
		}
	}
}

/*
 * lavender (mk_cppstill.py): the picture of a still, w x h in the first buffer, through the noise reduction into the second
 * one, then enlarged into the surface
 */
static bool
isp_still_out(uint32_t w, uint32_t h, uint8_t *va, const struct sweet_surface_plane *yp, const struct sweet_surface_plane *cp)
{
	const uint32_t n = w * h, st[2] = { w, w };
	const uint64_t pl[4] = { s_cpp_pa[0], s_cpp_pa[0] + n, s_cpp_pa[1], s_cpp_pa[1] + n };
	uint64_t t0 = mach_absolute_time(), t1, ns, ns1;
	sweet_dcache_flush((vm_offset_t)s_cpp_va[0], n * 3 / 2);
	sweet_dcache_flush((vm_offset_t)s_cpp_va[1], n * 3 / 2);
	static uint32_t pct[3];
	if (pct[1] == 0) {
		pct[0] = 50;
		pct[1] = 200;
		pct[2] = 150;
		PE_parse_boot_argn("lv_cpp_sty", &pct[0], sizeof(pct[0]));
		PE_parse_boot_argn("lv_cpp_stb", &pct[1], sizeof(pct[1]));
		PE_parse_boot_argn("lv_cpp_str", &pct[2], sizeof(pct[2]));
	}
	lv_cam_cpp_strength(pct[0], pct[1], pct[2]);
	const bool ok = lv_cam_cpp_begin(pl, st, w, h, s_cam_dg) && lv_cam_cpp_end();
	lv_cam_cpp_strength(100, 100, 100);
	const uint8_t *p = s_cpp_va[ok ? 1 : 0];
	if (ok) {
		sweet_dcache_flush((vm_offset_t)p, n * 3 / 2);
	}
	t1 = mach_absolute_time();
	const uint32_t W = yp->width & ~1u, H = yp->height & ~1u;
	const uint32_t g[8] = { w, w, w, h, yp->bytesPerRow, cp->bytesPerRow, W, H };
	const bool fit = lv_neon_fit(p, p + n, va + yp->offset, va + cp->offset, g);
	absolutetime_to_nanoseconds(t1 - t0, &ns);
	absolutetime_to_nanoseconds(mach_absolute_time() - t1, &ns1);
	LOG("still %ux%u: %s the CPP in %llu us, to %ux%u in %llu us%s", w, h, ok ? "through" : "WITHOUT", ns / 1000, W, H,
	    ns1 / 1000, fit ? "" : ": FAILED");
	return fit;
}

static void
isp_vfe_copy(uint8_t *va,''')

patch(I, '''	const uint32_t rx0 = ((rw - rwu) / 2) & ~1u, ry0 = ((rh - rhu) / 2) & ~1u;
	if (colw != W ||''', '''	const uint32_t rx0 = ((rw - rwu) / 2) & ~1u, ry0 = ((rh - rhu) / 2) & ~1u;
	/* lavender (mk_cppstill.py): a still: first at the sensor's size, into the CPP's buffer */
	static int cppStill = -1;
	if (cppStill < 0) {
		cppStill = 1;
		PE_parse_boot_argn("lv_cpp_still", &cppStill, sizeof(cppStill));
	}
	uint8_t *const fva = va;
	const struct sweet_surface_plane *const fyp = yp, *const fcp = cp;
	struct sweet_surface_plane np[2];
	bool still = cppStill != 0 && W > 2560 && W > rwu && H > rhu && (W & 15) == 0 && s_cam_neon != 0 && lv_cam_cpp_enabled();
	if (still) {
		const uint32_t nw = rwu & ~15u, nh = rhu & ~3u;
		isp_cpp_bufs();
		still = s_cpp_va[0] != NULL && s_cpp_va[1] != NULL && nw * nh * 3 / 2 <= ISP_CPP_BUF && nw >= 320;
		if (still) {
			if (s_cpp_when != 0) {          /* a frame of a 60 frames/s video still in there */
				s_cpp_when = 0;
				(void)lv_cam_cpp_end();
			}
			bzero(np, sizeof(np));
			np[0].width = np[0].bytesPerRow = np[1].bytesPerRow = W = nw;
			np[0].height = H = nh;
			np[1].width = nw / 2;
			np[1].height = nh / 2;
			np[1].offset = nw * nh;
			yp = &np[0];
			cp = &np[1];
			va = (uint8_t *)(uintptr_t)s_cpp_va[0];
		}
	}
	if (colw != W ||''')
patch(I, '''		s_job.neon = s_cam_neon != 0 && lv_ispn_begin(raw, geo, g3, af, s_cam_wb_r, s_cam_wb_b, front != 0, full, s_isp_col,
		    s_isp_nr);''', '''		static const int16_t nonr[2] = { 0, 0 };        /* (mk_cppstill.py) the CPP does it */
		s_job.neon = s_cam_neon != 0 && lv_ispn_begin(raw, geo, g3, af, s_cam_wb_r, s_cam_wb_b, front != 0, full, s_isp_col,
		    still ? nonr : s_isp_nr);''')
patch(I, '''	const bool hw = isp_vfe_fill(''', '''	const bool hw = !still && isp_vfe_fill(''')
patch(I, '''	sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	sweet_surface_touch(s);''', '''	const int mean = (int)(ysum / ((uint64_t)W * H));
	if (still) {                            /* (mk_cppstill.py) */
		if (!isp_still_out(W, H, fva, fyp, fcp)) {
			return -1;
		}
		va = fva;
		yp = fyp;
		cp = fcp;
		W = yp->width & ~1u;
		H = yp->height & ~1u;
	}
	sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	sweet_surface_touch(s);''')
patch(I, '''	return (int)(ysum / ((uint64_t)W * H));
}''', '''	return mean;
}''')
print("ok")
