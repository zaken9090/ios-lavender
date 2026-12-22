"""lavender DIAG (test branches only): every second Panorama picture white (lv_pano_blink=1).

A screenshot of Panorama's preview then shows a whole picture, a whole white one, or - when some stage shows a
picture that is being written - both in one frame. The phone can lie still for the test.

usage: python mk_panoblink.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()
old = '''	if (!isp_fit(p + ux, pc + ux, dv + yp->offset, dv + cp->offset, g)) {
		return false;
	}
'''
new = '''	static int blink = -1;                  /* DIAG (mk_panoblink.py) */
	static uint32_t blinks;
	if (blink < 0) {
		blink = 0;
		PE_parse_boot_argn("lv_pano_blink", &blink, sizeof(blink));
	}
	if ((blink & 1) != 0 && (blinks++ & 1) != 0) {
		memset(dv + yp->offset, 235, (size_t)yp->bytesPerRow * H);
		memset(dv + cp->offset, 128, (size_t)cp->bytesPerRow * (H / 2));
	} else
	if (!isp_fit(p + ux, pc + ux, dv + yp->offset, dv + cp->offset, g)) {
		return false;
	}
'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
# lv_pano_blink=2: every second picture of a tick's second output (Panorama's large preview) white
old = '''				if (s2 != NULL && !s_twin_done && (mean < 0 || isp_fill_camera(s2) < 0)) {
					isp_fill_pattern(s2, fno);
				}
'''
new = '''				if (s2 != NULL && !s_twin_done && (mean < 0 || isp_fill_camera(s2) < 0)) {
					isp_fill_pattern(s2, fno);
				}
				static int blink2 = -1;         /* DIAG (mk_panoblink.py) */
				if (blink2 < 0) {
					blink2 = 0;
					PE_parse_boot_argn("lv_pano_blink", &blink2, sizeof(blink2));
				}
				if ((blink2 & 2) != 0 && s2 != NULL && s2->planeCount >= 2 && (fno & 1) != 0) {
					uint8_t *bv = s2->gpuPool && s2->scanoutPhys != 0 ? (uint8_t *)topaz_gpu_pool_cached(s2->scanoutPhys) :
					    (uint8_t *)s2->kernelAddress();
					const struct sweet_surface_plane *by = &s2->planes[0];
					if (bv != NULL) {
						memset(bv + by->offset, 235, (size_t)by->bytesPerRow * by->height);
						sweet_dcache_flush((vm_offset_t)(bv + by->offset), (unsigned)((size_t)by->bytesPerRow * by->height));
					}
				}
'''
assert s.count(old) == 1, s.count(old)
open(path, 'w', newline='\n').write(s.replace(old, new))
print('ok')
