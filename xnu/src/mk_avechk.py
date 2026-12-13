r"""lavender DIAG: lv_ave_chk=1 counts, per encoded picture, the 16x16 blocks whose chroma no camera picture has
(Cb and Cr both above 200: magenta, both below 50: green) in what AVE hands Venus (patch 1420, diagnostic).

The first real still (run ph1213yg) carried solid magenta and green squares of one to four HEVC coding blocks.
Photos decodes HEIC in software (the D5500 tile session does not open), so they are in the bitstream: either the
picture Venus got already had them (the GPU pipeline before) or the encoder made them. This tells which.

usage: python mk_avechk.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderAve.cpp'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old[:60])
    s = s.replace(old, new)


sub('''static uint32_t s_ave_log = 100;
''', '''static uint32_t s_ave_log = 100;
static uint32_t s_ave_chk;              /* lavender DIAG (mk_avechk.py): lv_ave_chk=1 */
''')
sub('''	PE_parse_boot_argn("lv_ave_log", &s_ave_log, sizeof(s_ave_log));
''', '''	PE_parse_boot_argn("lv_ave_log", &s_ave_log, sizeof(s_ave_log));
	PE_parse_boot_argn("lv_ave_chk", &s_ave_chk, sizeof(s_ave_chk));
''')
sub('''	/* the copy into Venus's layout happens in here (after the wait for its input buffer): the surface is free after */
	t1 = mach_absolute_time();
	r = lv_venc_frame(fEnc, y, ybpr, uv, uvbpr, pts, key, ave_done, fl);''', '''	if (s_ave_chk != 0) {
		/* lavender DIAG (mk_avechk.py): 16x16 blocks of impossible chroma in the picture Venus gets */
		uint32_t mag = 0, grn = 0, fx = 0, fy = 0;
		for (uint32_t by = 0; by + 16 <= fH; by += 16) {
			for (uint32_t bx = 0; bx + 16 <= fW; bx += 16) {
				uint32_t cb = 0, cr = 0;
				for (uint32_t r2 = 0; r2 < 8; r2 += 2) {
					const uint8_t *c = uv + (size_t)(by / 2 + r2) * uvbpr + bx;
					for (uint32_t k = 0; k < 16; k += 4) {
						cb += c[k];
						cr += c[k + 1];
					}
				}
				cb /= 16;
				cr /= 16;
				if ((cb > 200 && cr > 200) || (cb < 50 && cr < 50)) {
					if (mag + grn == 0) {
						fx = bx;
						fy = by;
					}
					mag += cb > 200;
					grn += cb < 50;
				}
			}
		}
		IOLog("LV AVE CHK: client %u frame %u (%ux%u at %u,%u, %s): %u magenta and %u green 16x16 blocks in the input, first at %u,%u\\n",
		    fClient, fno, fW, fH, tx, ty, path, mag, grn, fx, fy);
	}
	/* the copy into Venus's layout happens in here (after the wait for its input buffer): the surface is free after */
	t1 = mach_absolute_time();
	r = lv_venc_frame(fEnc, y, ybpr, uv, uvbpr, pts, key, ave_done, fl);''')
open(path, 'w', newline='').write(s)
print('ok')
