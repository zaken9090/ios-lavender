"""lavender: the ISP's digital gain stops at 8x (patch 1498).

In the dark, and with the lens covered, the AE took the sensor to 16x and the ISP's digital gain on up to 64x, so
the preview of a black scene was grey noise boiling at every frame (user test 2026-12-17; 14x digital in a dim
room). An iPhone lets such a scene be dark. The ISP's digital gain now stops at lv_isp_dgmax (256ths, 2048 = 8x;
16384: as before).

usage: python mk_ispdgmax.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()
a = '''				s_cam_dg = (uint32_t)(want < 256 ? 256 : want > 16384 ? 16384 : want);
'''
assert s.count(a) == 1
s = s.replace(a, '''				static uint32_t dgmax;          /* lavender (mk_ispdgmax.py) */
				if (dgmax == 0) {
					dgmax = 2048;
					PE_parse_boot_argn("lv_isp_dgmax", &dgmax, sizeof(dgmax));
					dgmax = dgmax < 256 ? 256 : dgmax > 16384 ? 16384 : dgmax;
				}
				s_cam_dg = (uint32_t)(want < 256 ? 256 : want > dgmax ? dgmax : want);
''')
open(p, 'w', newline='').write(s)
print('mk_ispdgmax: ok')
