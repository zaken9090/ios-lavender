"""lavender: the camera frame conversion with tables (patch 1402).

isp_fill_camera (mk_camlive.py) turned each Bayer cell into an output pixel with, per colour, a 64-bit multiply
(black level, digital gain x white balance), a clamp and a gamma lookup: ~70 ms a 1504x1128 frame, ~14 preview frames
a second. The three steps are one function of the 10-bit raw value per colour; three 1024-entry tables, rebuilt
when the gains change (the AE moves the digital gain), do them with one load each.

usage: python mk_ispfast.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	uint64_t ysum = 0;
	int64_t gg = (int64_t)s_cam_dg << 8, gr = (int64_t)s_cam_dg * s_cam_wb_r, gb = (int64_t)s_cam_dg * s_cam_wb_b;''',
    '''	uint64_t ysum = 0;
	int64_t gg = (int64_t)s_cam_dg << 8, gr = (int64_t)s_cam_dg * s_cam_wb_r, gb = (int64_t)s_cam_dg * s_cam_wb_b;
	/* lavender (mk_ispfast.py): black level, gain and gamma of a 10-bit value per colour, one table each */
	static uint8_t lut[3][1024];
	static int64_t lutFor[3] = { -1, -1, -1 };
	const int64_t gains[3] = { gr, gg, gb };
	for (uint32_t c = 0; c < 3; c++) {
		if (lutFor[c] != gains[c]) {
			for (int v = 0; v < 1024; v++) {
				int o = (int)(((v - 64) * gains[c]) >> 18);
				lut[c][v] = s_cam_gamma[o < 0 ? 0 : o > 255 ? 255 : o];
			}
			lutFor[c] = gains[c];
		}
	}
	const uint8_t *lr = lut[0], *lg = lut[1], *lb = lut[2];''')
sub('''			R = (int)(((R - 64) * gr) >> 18);         /* 10 bits, black 64, digital gain x white balance -> 8 bits */
			G = (int)(((G - 64) * gg) >> 18);
			B = (int)(((B - 64) * gb) >> 18);
			R = s_cam_gamma[R < 0 ? 0 : R > 255 ? 255 : R];
			G = s_cam_gamma[G < 0 ? 0 : G > 255 ? 255 : G];
			B = s_cam_gamma[B < 0 ? 0 : B > 255 ? 255 : B];''',
    '''			R = lr[R];                                 /* 10 bits, black 64, digital gain x white balance, gamma */
			G = lg[G];
			B = lb[B];''')

# (diagnostic) the time in the raw line copies, the rest is the conversion
sub('''		if (have != ry || seq != s_cam_seq_lines) {
			uint32_t n = rs < sizeof(lines[0]) ? rs : (uint32_t)sizeof(lines[0]);''', '''		if (have != ry || seq != s_cam_seq_lines) {
			uint64_t c0 = mach_absolute_time();
			uint32_t n = rs < sizeof(lines[0]) ? rs : (uint32_t)sizeof(lines[0]);''')
sub('''			have = ry;
			s_cam_seq_lines = seq;
		}''', '''			have = ry;
			s_cam_seq_lines = seq;
			copy_abs += mach_absolute_time() - c0;
		}''')
sub('''	uint64_t ysum = 0;
	int64_t gg''', '''	uint64_t ysum = 0, copy_abs = 0;
	int64_t gg''')
sub('''		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);''', '''		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		uint64_t cns = 0;
		absolutetime_to_nanoseconds(copy_abs, &cns);
		LOG("camera frame %u: %llu ms of it in the raw line copies", n, cns / 1000000);''')

open(path, 'w', newline='').write(s)
print('mk_ispfast: ok')
