r"""lavender DIAG: what breaks the camera path after it was taken down once (patch 1438).

A cold lv:camraw f writes frames; any session after a cam_rdi_off() (camraw of either camera, the iOS flip) gets only
VFE bus overflows. lv_cam_offdiag bit 0: keep the VFE0 power domain on when the path goes down; bit 1: write the
VFE's SMMU stream entries again (S2CR, then SMR) even when one is found.

usage: python mk_camoffdiag.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:80])
    s = s.replace(old, new)


rep('''	wr(cam_mmcc, 0x3664, rd(cam_mmcc, 0x3664) | 1);         /* VFE0 power domain off */''',
    '''	uint32_t offdiag = 0;                   /* lavender DIAG (mk_camoffdiag.py) */
	(void)PE_parse_boot_argn("lv_cam_offdiag", &offdiag, sizeof(offdiag));
	if (!(offdiag & 1)) {
		wr(cam_mmcc, 0x3664, rd(cam_mmcc, 0x3664) | 1);         /* VFE0 power domain off */
	}''')
rep('''		if (smr_hit(smr, 0xc00)) {
			printf("LV CAM: rdi: SMR%u 0x%08x passes the VFE already (S2CR 0x%08x)\\n", i, smr, smmu_rd(0xc00 + 4 * i));
			return true;
		}''', '''		if (smr_hit(smr, 0xc00)) {
			printf("LV CAM: rdi: SMR%u 0x%08x passes the VFE already (S2CR 0x%08x)\\n", i, smr, smmu_rd(0xc00 + 4 * i));
			uint32_t offdiag = 0;           /* lavender DIAG (mk_camoffdiag.py) */
			(void)PE_parse_boot_argn("lv_cam_offdiag", &offdiag, sizeof(offdiag));
			if (offdiag & 2) {
				for (uint32_t j = i; j < nsmr && j < 128; j++) {
					uint32_t e = smmu_rd(0x800 + 4 * j), sc = smmu_rd(0xc00 + 4 * j);
					if ((e >> 31) && (e & 0xffff) >= 0xc00 && (e & 0xffff) < 0xc04) {
						smmu_wr(0x800 + 4 * j, e & ~(1u << 31));
						smmu_wr(0xc00 + 4 * j, sc);
						smmu_wr(0x800 + 4 * j, e);
						printf("LV CAM: rdi: DIAG SMR%u 0x%08x S2CR 0x%08x written again\\n", j, smmu_rd(0x800 + 4 * j),
						    smmu_rd(0xc00 + 4 * j));
					}
				}
			}
			return true;
		}''')
open(path, 'w', newline='').write(s)
