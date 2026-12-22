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
	if (blink != 0 && (blinks++ & 1) != 0) {
		memset(dv + yp->offset, 235, (size_t)yp->bytesPerRow * H);
		memset(dv + cp->offset, 128, (size_t)cp->bytesPerRow * (H / 2));
	} else
	if (!isp_fit(p + ux, pc + ux, dv + yp->offset, dv + cp->offset, g)) {
		return false;
	}
'''
assert s.count(old) == 1, s.count(old)
open(path, 'w', newline='\n').write(s.replace(old, new))
print('ok')
