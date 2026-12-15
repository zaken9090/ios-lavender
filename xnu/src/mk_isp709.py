r"""lavender: the ISP's video-range frames in BT.709, as iOS tags them (patch 1459).

The raw-to-4:2:0 conversion used the BT.601 matrix for every stream. H10ISP tags the camera's frames by format:
Photo's full-range '420f' as BT.601 (matrix; P3 primaries), Video's and Slo-mo's video-range '420v' as BT.709
(primaries, transfer and matrix; seen on the Preview Scaler's input, 2026-12-15). Whatever reads the '420v' frames
with the 709 matrix (the encoder's colour info, the Preview Scaler's 709 -> P3 conversion in M2S, the display)
got slightly wrong colours: greens and reds shifted, the luma of saturated colours off. Now video-range output
is converted with the BT.709 matrix (256ths: Y 54 183 19, Cb -29 -99 128, Cr 128 -116 -12), full range stays
BT.601. lv_isp_709=0: BT.601 for both, as before.

usage: python mk_isp709.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static uint32_t s_cam_dual = 1;''', '''static uint32_t s_cam_dual = 1;
static uint32_t s_isp_709 = 1;          /* lavender (mk_isp709.py): video range in BT.709 */''')
sub('''	const bool front = s_job.front != 0, full = s_job.full != 0;''',
    '''	const bool front = s_job.front != 0, full = s_job.full != 0;
	/* lavender (mk_isp709.py): video range ('420v') in BT.709 as iOS tags it, full range ('420f') in BT.601 */
	const bool m709 = !full && s_isp_709 != 0;
	const int kyr = m709 ? 54 : 77, kyg = m709 ? 183 : 150, kyb = m709 ? 19 : 29;
	const int kbr = m709 ? -29 : -43, kbg = m709 ? -99 : -85, krg = m709 ? -116 : -107, krb = m709 ? -12 : -21;''')
sub('''			Y = (77 * R + 150 * G + 29 * B) >> 8;''', '''			Y = (kyr * R + kyg * G + kyb * B) >> 8;''')
sub('''			cb = 128 + ((-43 * R - 85 * G + 128 * B) >> 8);
			cr = 128 + ((128 * R - 107 * G - 21 * B) >> 8);''', '''			cb = 128 + ((kbr * R + kbg * G + 128 * B) >> 8);
			cr = 128 + ((128 * R + krg * G + krb * B) >> 8);''')
sub('''	PE_parse_boot_argn("lv_cam_bands", &s_cam_bands, sizeof(s_cam_bands));''',
    '''	PE_parse_boot_argn("lv_cam_bands", &s_cam_bands, sizeof(s_cam_bands));
	PE_parse_boot_argn("lv_isp_709", &s_isp_709, sizeof(s_isp_709));        /* (mk_isp709.py) */''')
open(path, 'w', newline='').write(s)
print('mk_isp709: ok')
