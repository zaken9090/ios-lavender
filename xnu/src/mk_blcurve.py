r"""lavender: the brightness slider follows x^3 (patch 1358).

User, 2026-12-10 (sweetbl=1): above about 80 % of the slider no change is felt. Checked: iOS asks for the
nits of the table the whole way (runs lb1210d, cc1210c: no step above 21 nits, 0.80 -> 311, 1.00 -> 500),
the WLED has no fault flag at the top and the battery power keeps rising to level 0xfff (run ls1210c), so
the panel does get brighter. The table (mk_blprops.py: x^2.2) put 62 % of the light at 80 % of the slider:
the top fifth changed the light 1.6 times, the bottom fifth 4 times. iPhones are near x^3 (half the slider
is about a seventh of the light); with it 80 % is 51 %, the top fifth changes the light 1.9 times.

lv_bl_gamma = 22 | 26 | 30 (tenths; default 30) picks the curve of backlight-marketing-table.

usage: python mk_blcurve.py XNU_TREE   (after mk_logosettle.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()

old = '''	/* the slider, 17 points evenly over 0..1: nits = min + (max - min) * x^2.2 */
	static const uint16_t curve[17] = {     /* x^2.2 in 1/10000 */
		0, 22, 103, 252, 474, 774, 1156, 1622, 2176, 2820, 3556, 4385, 5310, 6333, 7454, 8676, 10000
	};
'''
rows = []
for g in (2.2, 2.6, 3.0):
    rows.append('		{ ' + ', '.join(str(round((i / 16) ** g * 10000)) for i in range(17)) + f' }},     /* x^{g} */\n')
new = '''	/*
	 * the slider, 17 points evenly over 0..1: nits = min + (max - min) * x^g in 1/10000.
	 * lavender (mk_blcurve.py): lv_bl_gamma = 22, 26 or 30 (default: iPhones are near x^3, and with x^2.2
	 * the top fifth of the slider changed the light only 1.6 times).
	 */
	static const uint16_t curves[3][17] = {
''' + ''.join(rows) + '''	};
	uint32_t gamma = 30;
	(void)PE_parse_boot_argn("lv_bl_gamma", &gamma, sizeof(gamma));
	const uint16_t *curve = curves[gamma <= 22 ? 0 : gamma <= 26 ? 1 : 2];
'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(path, 'w', newline='').write(s)
print('mk_blcurve: ok')
