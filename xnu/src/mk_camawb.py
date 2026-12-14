r"""lavender: automatic white balance, one per camera (patch 1443).

The conversion used two fixed white-balance gains (R 346/256, B 561/256: the grey world of one rear-camera run,
cr1212c) for both cameras and every light, so a warm lamp gave orange pictures and the front camera's own colour
response was never balanced. Now the frame's statistics set them, as an ISP's AWB does:

- every 4th output row, each new Bayer cell in the mid-tones (green above black + 32, no channel near saturation)
  adds its linear R, G, B to the sums of all cells, and to the sums of the near-grey cells (with the gains in force,
  red and blue within 25 % of green);
- after the frame: the near-grey cells give the gains when they are at least 2 % of the counted cells, else all
  cells (grey world); gains R 160..1000/256, B 160..1200/256; the gains in force move 1/8 of the way per frame;
- each camera keeps its own gains (switching cameras starts from that camera's last ones).

lv_cam_awb=0, or lv_cam_wb_r / lv_cam_wb_b given, keep fixed gains as before. The ISP metadata (AWB section, the
display flash's colour) follows the gains in force.

usage: python mk_camawb.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:80])
    s = s.replace(old, new)


rep('''static uint32_t s_cam_wb_r = 346, s_cam_wb_b = 561;     /* 1/256: the grey-world gains of run cr1212c */
''', '''static uint32_t s_cam_wb_r = 346, s_cam_wb_b = 561;     /* 1/256: the grey-world gains of run cr1212c */
/* lavender (mk_camawb.py): automatic white balance (lv_cam_awb), each camera's gains (0 back, 1 front) */
static uint32_t s_cam_awb = 1;
static uint32_t s_awb_r[2] = { 346, 346 }, s_awb_b[2] = { 561, 561 };
static int s_awb_cam = -1;
''')

rep('''static struct {
	uint64_t ysum, asum, asumY, an, gsum, gn;
} s_band_out[ISP_NBAND];''', '''static struct {
	uint64_t ysum, asum, asumY, an, gsum, gn;
	uint64_t wr, wg, wb, wn, nr, ng, nb, nn;        /* (mk_camawb.py) all mid-tone cells / the near-grey ones */
} s_band_out[ISP_NBAND];''')

rep('''	uint64_t ysum = 0, asum = 0, asumY = 0, an = 0, gsum = 0;
	uint32_t have = ~0u;''', '''	uint64_t ysum = 0, asum = 0, asumY = 0, an = 0, gsum = 0;
	uint64_t wr = 0, wg = 0, wb = 0, wn = 0, nr = 0, ng = 0, nb = 0, nn = 0;      /* (mk_camawb.py) */
	const int64_t awr = s_cam_wb_r, awb = s_cam_wb_b;
	uint32_t have = ~0u;''')

rep('''		uint32_t lastb = ~0u;
		int Y = 0, cb = 0, cr = 0;''', '''		uint32_t lastb = ~0u;
		int Y = 0, cb = 0, cr = 0;
		const bool stat = (y & 3) == 0;         /* (mk_camawb.py) the white balance's rows */''')

rep('''			rowG = (uint32_t)(G > 64 ? G - 64 : 0);         /* (mk_ispreuse.py) this cell's (kept for its repeats) */
			gsum += rowG;
''', '''			rowG = (uint32_t)(G > 64 ? G - 64 : 0);         /* (mk_ispreuse.py) this cell's (kept for its repeats) */
			gsum += rowG;
			/* lavender (mk_camawb.py): mid-tone cells for the white balance; near-grey with the gains in force */
			if (stat && G > 96 && G < 960 && R < 960 && B < 960) {
				int64_t lr0 = R > 64 ? R - 64 : 0, lg0 = G - 64, lb0 = B > 64 ? B - 64 : 0;
				wr += (uint64_t)lr0;
				wg += (uint64_t)lg0;
				wb += (uint64_t)lb0;
				wn++;
				int64_t dr = ((lr0 * awr) >> 8) - lg0, db = ((lb0 * awb) >> 8) - lg0;
				if (4 * (dr < 0 ? -dr : dr) < lg0 && 4 * (db < 0 ? -db : db) < lg0) {
					nr += (uint64_t)lr0;
					ng += (uint64_t)lg0;
					nb += (uint64_t)lb0;
					nn++;
				}
			}
''')

rep('''	s_band_out[k].gn = (uint64_t)(y1 - y0) * W;
}''', '''	s_band_out[k].gn = (uint64_t)(y1 - y0) * W;
	s_band_out[k].wr = wr;                  /* (mk_camawb.py) */
	s_band_out[k].wg = wg;
	s_band_out[k].wb = wb;
	s_band_out[k].wn = wn;
	s_band_out[k].nr = nr;
	s_band_out[k].ng = ng;
	s_band_out[k].nb = nb;
	s_band_out[k].nn = nn;
}''')

# the camera's own gains before the frame is converted
rep('''	/* Bayer: main GRBG (G R / B G), front BGGR (B G / G R) */
	s_af_front = front;''', '''	/* Bayer: main GRBG (G R / B G), front BGGR (B G / G R) */
	s_af_front = front;
	/* lavender (mk_camawb.py): switching cameras: that camera's last gains */
	if (s_cam_awb && s_awb_cam != (front ? 1 : 0)) {
		s_awb_cam = front ? 1 : 0;
		s_cam_wb_r = s_awb_r[s_awb_cam];
		s_cam_wb_b = s_awb_b[s_awb_cam];
	}''')

rep('''	uint64_t ysum = 0, asum = 0, asumY = 0, an = 0, gsum = 0, gn = 0;
	for (uint32_t k = 0; k < s_job.bands; k++) {
		ysum += s_band_out[k].ysum;''', '''	uint64_t ysum = 0, asum = 0, asumY = 0, an = 0, gsum = 0, gn = 0;
	uint64_t awr = 0, awg = 0, awb = 0, awn = 0, anr = 0, ang = 0, anb = 0, ann = 0;     /* (mk_camawb.py) */
	for (uint32_t k = 0; k < s_job.bands; k++) {
		awr += s_band_out[k].wr;
		awg += s_band_out[k].wg;
		awb += s_band_out[k].wb;
		awn += s_band_out[k].wn;
		anr += s_band_out[k].nr;
		ang += s_band_out[k].ng;
		anb += s_band_out[k].nb;
		ann += s_band_out[k].nn;
		ysum += s_band_out[k].ysum;''')

rep('''	if (gn != 0) {
		s_cam_lin16 = (uint32_t)(gsum * 4 / gn);        /* 10-bit above black / 4 = 8-bit, x16 */
	}''', '''	if (gn != 0) {
		s_cam_lin16 = (uint32_t)(gsum * 4 / gn);        /* 10-bit above black / 4 = 8-bit, x16 */
	}
	/* lavender (mk_camawb.py): the white balance: the near-grey cells when there are enough, else grey world */
	bool awb_grey = false;
	if (s_cam_awb && awn >= 256) {
		awb_grey = ann * 50 >= awn && ann >= 64;
		uint64_t sr = awb_grey ? anr : awr, sg = awb_grey ? ang : awg, sb = awb_grey ? anb : awb;
		if (sr != 0 && sb != 0 && sg != 0) {
			int64_t tr = (int64_t)(sg * 256 / sr), tb = (int64_t)(sg * 256 / sb);
			tr = tr < 160 ? 160 : tr > 1000 ? 1000 : tr;
			tb = tb < 160 ? 160 : tb > 1200 ? 1200 : tb;
			int64_t r0 = s_cam_wb_r, b0 = s_cam_wb_b, dr = (tr - r0) / 8, db = (tb - b0) / 8;
			dr = dr != 0 ? dr : (tr > r0) - (tr < r0);
			db = db != 0 ? db : (tb > b0) - (tb < b0);
			s_cam_wb_r = (uint32_t)(r0 + dr);
			s_cam_wb_b = (uint32_t)(b0 + db);
			s_awb_r[front ? 1 : 0] = s_cam_wb_r;
			s_awb_b[front ? 1 : 0] = s_cam_wb_b;
		}
	}''')

rep('''		    mid[3], mid[4], s_cam_dg, ym[0], cm[0], cm[1], yp->width, yp->height, yp->bytesPerRow, cp->width, cp->height,
		    cp->bytesPerRow);
	}''', '''		    mid[3], mid[4], s_cam_dg, ym[0], cm[0], cm[1], yp->width, yp->height, yp->bytesPerRow, cp->width, cp->height,
		    cp->bytesPerRow);
		/* lavender (mk_camawb.py) */
		LOG("camera frame %u: white balance R %u/256 B %u/256 (%s, %llu of %llu cells near grey)", n, s_cam_wb_r,
		    s_cam_wb_b, !s_cam_awb ? "fixed" : awb_grey ? "grey cells" : "grey world", ann, awn);
	}''')

rep('''	PE_parse_boot_argn("lv_cam_wb_r", &s_cam_wb_r, sizeof(s_cam_wb_r));
	PE_parse_boot_argn("lv_cam_wb_b", &s_cam_wb_b, sizeof(s_cam_wb_b));''', '''	/* lavender (mk_camawb.py): fixed gains given: no automatic white balance */
	PE_parse_boot_argn("lv_cam_awb", &s_cam_awb, sizeof(s_cam_awb));
	if (PE_parse_boot_argn("lv_cam_wb_r", &s_cam_wb_r, sizeof(s_cam_wb_r)) |
	    PE_parse_boot_argn("lv_cam_wb_b", &s_cam_wb_b, sizeof(s_cam_wb_b))) {
		s_cam_awb = 0;
	}''')
open(path, 'w', newline='').write(s)
