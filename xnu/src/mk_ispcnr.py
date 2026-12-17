"""lavender: less colour noise in dark scenes (patch 1494).

The matrix of mk_ispccm.py subtracts green from red and blue, which the light of a lamp has little of to begin with: in a dark
room (total gain 100x, run cc1217p1) flat areas had colour noise of 13-18 levels in Cb. The conversion now filters the chroma
rows (ispn_cnr in LavenderIspNeon.h: a running value down the rows, four neighbours each side along the row, differences
limited). The limit is twice the noise to expect: shot noise in square-root coded values does not depend on the
brightness, only on the gain, so sigma = 0.9 sqrt(gain x sum of weight^2 x white balance) for Cb and Cr. In good
light the limit is below 3 levels and the filter is off. tests/ispneon.cpp has the scalar model.
lv_isp_cnr=N: percent of that limit (default 100, 0 off).

usage: python mk_ispcnr.py XNU_TREE
"""
import os
import shutil
import sys

T = sys.argv[1]


def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:80])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)


shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'LavenderIspNeon.h'), T + '/iokit/Kernel/arm/LavenderIspNeon.h')
edit('/iokit/Kernel/arm/LavenderNeon.cpp', [
    ('''    uint32_t awb, bool front, bool full, const int16_t *col);
''', '''    uint32_t awb, bool front, bool full, const int16_t *col, const int16_t *nr);
'''),
    ('''    uint32_t awb, bool front, bool full, const int16_t *col)
{
''', '''    uint32_t awb, bool front, bool full, const int16_t *col, const int16_t *nr)
{
'''),
    ('''	memcpy(j->col, col, sizeof(j->col));    /* (mk_ispccm.py) */
''', '''	memcpy(j->col, col, sizeof(j->col));    /* (mk_ispccm.py) */
	memcpy(j->nr, nr, sizeof(j->nr));       /* (mk_ispcnr.py) */
'''),
])
edit('/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''    uint32_t awb, bool front, bool full, const int16_t *col);
''', '''    uint32_t awb, bool front, bool full, const int16_t *col, const int16_t *nr);
'''),
    ('''static int16_t s_isp_col[7];            /* ispn_colour: luma's weights (128ths), chroma's (4096ths) */
''', '''static int16_t s_isp_col[7];            /* ispn_colour: luma's weights (128ths), chroma's (4096ths) */
static uint32_t s_isp_cnr = 100;        /* lavender (mk_ispcnr.py): lv_isp_cnr, percent */
static int16_t s_isp_nr[2];             /* the colour noise filter's limits for Cb, Cr; 0: off */
'''),
    ('''	lv_ispn_colour(m, full, !full && s_isp_709 != 0, s_isp_col);
''', '''	lv_ispn_colour(m, full, !full && s_isp_709 != 0, s_isp_col);
	/* lavender (mk_ispcnr.py): twice the noise to expect in Cb and Cr: 1.8 sqrt(gain x sum of weight^2 x white balance) */
	if (!cc) {
		lv_cam_live_exp(&lines, &gain, &vts);
	}
	for (unsigned i = 0; i < 2; i++) {
		const int64_t r = s_isp_col[3 + 2 * i], b = s_isp_col[4 + 2 * i], g = -(r + b);         /* 4096ths */
		const uint64_t w = (uint64_t)(r * r * (int64_t)s_cam_wb_r + g * g * 256 + b * b * (int64_t)s_cam_wb_b) >> 24;     /* 256ths */
		/* the square, 256ths: 3.24 x gain (32nds) x digital gain (256ths) x w */
		const uint64_t q = (uint64_t)gain * s_cam_dg * w / (32 * 256) * 324 / 100 * s_isp_cnr / 100 * s_isp_cnr / 100;
		int16_t t = 0;
		while (t < 40 && (uint64_t)(t + 1) * (uint64_t)(t + 1) * 256 <= q) {
			t++;
		}
		s_isp_nr[i] = t;
	}
	if (s_isp_nr[0] < 3) {
		s_isp_nr[0] = s_isp_nr[1] = 0;
	}
'''),
    ('''matrix at %u/256 (gain %u/32 x %u/256), %s: luma %d %d %d /128, Cb %d %d, Cr %d %d",
''', '''matrix at %u/256 (gain %u/32 x %u/256), %s: luma %d %d %d /128, Cb %d %d, Cr %d %d, noise limits %d %d",
'''),
    ('''		    s_isp_col[3], s_isp_col[4], s_isp_col[5], s_isp_col[6]);
''', '''		    s_isp_col[3], s_isp_col[4], s_isp_col[5], s_isp_col[6], s_isp_nr[0], s_isp_nr[1]);
'''),
    ('''	PE_parse_boot_argn("lv_isp_ccm", &s_isp_ccm, sizeof(s_isp_ccm));        /* (mk_ispccm.py) */
''', '''	PE_parse_boot_argn("lv_isp_ccm", &s_isp_ccm, sizeof(s_isp_ccm));        /* (mk_ispccm.py) */
	PE_parse_boot_argn("lv_isp_cnr", &s_isp_cnr, sizeof(s_isp_cnr));        /* (mk_ispcnr.py) */
	s_isp_cnr = s_isp_cnr > 400 ? 400 : s_isp_cnr;
'''),
    ('''s_cam_wb_r, s_cam_wb_b, front != 0, full, s_isp_col);
''', '''s_cam_wb_r, s_cam_wb_b, front != 0, full, s_isp_col,
		    s_isp_nr);
'''),
])
print('mk_ispcnr: ok')
