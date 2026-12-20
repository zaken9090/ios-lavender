"""DIAG (not for the repo's main): lv_cam_pairfake=1: a portrait photo's wide picture is the main camera's, shifted as if a round thing
stood 1 m away before a wall 3 m away."""
import sys
p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()
def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:90])
    s = s.replace(a, b)
sub('''static uint32_t isp_lens_meta(uint8_t *m, uint32_t size, uint32_t end);

static void
isp_still(''', '''static uint32_t isp_lens_meta(uint8_t *m, uint32_t size, uint32_t end);

static uint32_t s_pairfake;
static void
isp_pairfake(SweetSurface *d)
{
	uint8_t *v = (uint8_t *)d->kernelAddress();
	if (v == NULL || d->planeCount < 2) {
		return;
	}
	const uint32_t near_ = 2986 * 10 / 1000, far_ = 2986 * 10 / 3000;        /* pixels: focal x 10 mm / distance */
	uint8_t *tmp = (uint8_t *)IOMallocData(8192);
	for (uint32_t p = 0; p < 2 && tmp != NULL; p++) {
		const uint32_t h = d->height >> p, bpr = d->planes[p].bytesPerRow, w = MIN(d->width, 4096u);
		const int32_t n = (int32_t)(near_ & ~1u), f = (int32_t)(far_ & ~1u);
		for (uint32_t y = 0; y < h; y++) {
			uint8_t *o = v + d->planes[p].offset + (uint64_t)y * bpr;
			const int32_t Y = (int32_t)(y << p) - (int32_t)d->height / 2;
			memcpy(tmp, o, w);
			for (uint32_t x = 0; x < w; x++) {
				const int32_t sx = (int32_t)x - n, X = sx - (int32_t)d->width / 2 + 200;
				if (sx >= 0 && X * X + Y * Y < 400 * 400) {
					o[x] = tmp[sx];
				} else if ((int32_t)x >= f) {
					o[x] = tmp[x - (uint32_t)f];
				}
			}
		}
	}
	if (tmp != NULL) {
		IOFreeData(tmp, 8192);
	}
	sweet_dcache_flush((vm_offset_t)v, (unsigned)d->allocSize);
	LOG("t=%u the wide photo: a made-up pair", isp_ms());
}

static void
isp_still(''')
sub('''	const bool duo = s_duo != 0 && s_dep_asked != 0 && s_isp_run == 3 && bi->pool < ISP_TP;
''', '''	const bool wide_ = s_duo != 0 && s_dep_asked != 0 && s_isp_run == 3 && bi->pool < ISP_TP, duo = wide_ && !s_pairfake;
''')
sub('''			isp_fill_pattern(si, fno);
		}
		if (s_shot.raw != NULL) {
''', '''			isp_fill_pattern(si, fno);
		} else if (wide_ && s_pairfake) {
			isp_pairfake(si);
		}
		if (s_shot.raw != NULL) {
''')
sub('''	PE_parse_boot_argn("lv_cam_fpx", &s_cam_fpx, sizeof(s_cam_fpx));        /* (mk_isplens.py) */
''', '''	PE_parse_boot_argn("lv_cam_fpx", &s_cam_fpx, sizeof(s_cam_fpx));        /* (mk_isplens.py) */
	PE_parse_boot_argn("lv_cam_pairfake", &s_pairfake, sizeof(s_pairfake));
''')
open(p, 'w', newline='\n').write(s)
