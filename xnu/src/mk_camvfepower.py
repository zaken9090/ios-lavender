r"""lavender: the VFE0 power domain stays up once the camera path was set (patch 1438).

A cold camera session writes frames, but every session after a path take-down (lv:camraw of either camera, the iOS
flip to the front camera) got only VFE bus overflows ("frames written 0, overflow 315"). Runs cf1214zn-zp: keeping
the VFE0 power domain (MMCC 0x3664) on when the path goes down cures it; writing the VFE's SMMU stream entries again
does not. Some VFE state that our path set-up does not program is lost with the power domain. Now cam_rdi_clk_off()
turns the clocks off and leaves the domain up; lv_cam_vfe_off=1 powers it off as before.

usage: python mk_camvfepower.py XNU_TREE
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
    '''	/* lavender (mk_camvfepower.py): the VFE0 power domain stays up - after it was off once, the VFE's bus
	 * overflowed on every frame of the next session (some state our set-up does not write is lost) */
	uint32_t vfe_off = 0;
	(void)PE_parse_boot_argn("lv_cam_vfe_off", &vfe_off, sizeof(vfe_off));
	if (vfe_off) {
		wr(cam_mmcc, 0x3664, rd(cam_mmcc, 0x3664) | 1);         /* VFE0 power domain off */
	}''')
open(path, 'w', newline='').write(s)
