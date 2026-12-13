r"""lavender: the ISP's autofocus speaks H10ISP's focus commands and AF metadata (patch 1424).

On top of the contrast AF (mk_af.py): iOS's autofocus processor (in mediaserverd) drives focus through ISP
commands and reads the AF section of each frame's metadata. Taken now:
- 0x407 auto-focus now, 0x8408 peak-tracking focus, 0x8415 FocusNow (+0xd lock after focus, +0x28 command ID):
  a scan; with "lock" the lens then stays until continuous AF is switched on again;
- 0x702 manual focus (+0xc position 0..255, +0x10 command tag): the lens there, no automatic scans;
- 0x840f continuous AF (+0xc on/off); 0x8409 focus mode (kept, read back by 0x840a);
- 0x8401 AF window (+0xc index 0..15, +0x10 u16 x, y, width, height on a 0..1000 scale; iOS's default is a 5x3 grid
  around the middle): the sharpness is measured in the box around the windows (else the middle third);
- 0x8403 window weights (the end of a window set): new windows (a tap on the preview) start a scan;
- getters 0x703 (position), 0x709 (DAC code).
AF section (3): focus score +0x0 and window 0's +0x1c, scan position +0x8, one-shot busy +0x16, stable +0x18,
position +0x1a / +0xd3e, lens moving +0x1a8, focus mode +0x1ac, focusing state +0xaa8 (1 scanning), continuous AF
+0xaac, last focused position / score +0xaca / +0xacc, the manual tag +0xaa4 and the FocusNow ID +0xad8 echoed.
Position scale: 0 infinity .. 255 macro over the codes lv_af_lo..lv_af_hi.

usage: python mk_afios.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, s.count(old), old[:70])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch('iokit/Kernel/arm/LavenderIsp.cpp', [
('''static struct {
	int phase;                      /* 0 idle (locked), 1 coarse scan, 2 fine scan */
	uint32_t code, wait, best, bestv, lo, hi, step, falls, positions, lockv, lockmean, drift, fno, still, lastmean;
	uint64_t t0;
} s_afs;
''', '''static struct {
	int phase;                      /* 0 idle (locked), 1 coarse scan, 2 fine scan */
	uint32_t code, wait, best, bestv, lo, hi, step, falls, positions, lockv, lockmean, drift, fno, still, lastmean;
	uint64_t t0;
	/* (mk_afios.py) iOS's side: a one-shot scan asked for, hold after it, manual position, continuous AF, the
	 * echoed tags, focus mode, window 0 (full-sensor x, y, w, h; w 0: the middle third) */
	uint32_t oneshot, hold, manual, cont, focustag, mantag, mode, lastpos, lastscore, winnew;
	uint16_t win[16][4];
} s_afs;

/* (mk_afios.py) lens code <-> iOS's position (0 infinity .. 255 macro) */
static uint32_t
isp_af_pos(uint32_t code)
{
	uint32_t lo = s_af_lo, hi = s_af_hi > s_af_lo ? s_af_hi : s_af_lo + 1;
	return code <= lo ? 0 : code >= hi ? 255 : (code - lo) * 255 / (hi - lo);
}

static uint32_t
isp_af_code(uint32_t pos)
{
	uint32_t lo = s_af_lo, hi = s_af_hi > s_af_lo ? s_af_hi : s_af_lo + 1;
	return lo + (pos > 255 ? 255 : pos) * (hi - lo) / 255;
}
'''),
# the scan reports one-shot completion
('''			s_afs.phase = 0;
			s_afs.lockv = s_afs.bestv;
			s_afs.lockmean = mean;
			s_afs.drift = 0;
			lv_cam_live_af(s_afs.best);''', '''			s_afs.phase = 0;
			s_afs.lockv = s_afs.bestv;
			s_afs.lockmean = mean;
			s_afs.drift = 0;
			s_afs.oneshot = 0;              /* (mk_afios.py) */
			s_afs.lastpos = isp_af_pos(s_afs.best);
			s_afs.lastscore = s_afs.bestv;
			lv_cam_live_af(s_afs.best);'''),
# no automatic scans in manual or held mode, unless one-shot asked
('''	if (s_afs.phase == 0) {
		if (s_afs.lockv == 0) {
			isp_af_scan("start", mean);
			return;
		}''', '''	if (s_afs.phase == 0 && s_afs.oneshot) {
		isp_af_scan("asked by iOS", mean);      /* (mk_afios.py) */
		return;
	}
	if (s_afs.phase == 0 && (s_afs.manual || s_afs.hold || !s_afs.cont)) {
		return;
	}
	if (s_afs.phase == 0) {
		if (s_afs.lockv == 0) {
			isp_af_scan("start", mean);
			return;
		}'''),
# sharpness window from window 0
('''		if (y >= H / 3 && y < 2 * H / 3 && (y & 1) == 0) {      /* (mk_af.py) sharpness of the middle third */
			for (uint32_t x = W / 3; x < 2 * W / 3; x++) {
				int d = (int)yo[x] + (int)yo[x + 1] - (int)yo[x - 2] - (int)yo[x - 3];
				d = d < 0 ? -d : d;
				asum += d > 6 ? (uint32_t)(d * d) : 0;
				asumY += yo[x];
			}
			an += W / 3;
		}''', '''		if (y >= s_job.ay0 && y < s_job.ay1 && (y & 1) == 0) {  /* (mk_af.py, mk_afios.py) sharpness of the AF window */
			for (uint32_t x = s_job.ax0; x < s_job.ax1; x++) {
				int d = (int)yo[x] + (int)yo[x + 1] - (int)yo[x - 2] - (int)yo[x - 3];
				d = d < 0 ? -d : d;
				asum += d > 6 ? (uint32_t)(d * d) : 0;
				asumY += yo[x];
			}
			an += s_job.ax1 - s_job.ax0;
		}'''),
('''	uint32_t rw, rh, rs, W, H, front, full, bands;
} s_job;''', '''	uint32_t rw, rh, rs, W, H, front, full, bands;
	uint32_t ax0, ax1, ay0, ay1;            /* (mk_afios.py) the AF window in output pixels */
} s_job;'''),
('''	s_job.bands = s_band_threads + 1 < s_cam_bands ? s_band_threads + 1 : s_cam_bands;''',
 '''	s_job.bands = s_band_threads + 1 < s_cam_bands ? s_band_threads + 1 : s_cam_bands;
	/* (mk_afios.py) the box around iOS's AF windows (0..1000 on both axes), else the middle third */
	{
		uint32_t x0 = 1000, y0 = 1000, x1 = 0, y1 = 0;
		for (unsigned i = 0; i < 16; i++) {
			const uint16_t *w = s_afs.win[i];
			if (w[2] != 0 && w[3] != 0 && w[0] + w[2] <= 1000u && w[1] + w[3] <= 1000u) {
				x0 = w[0] < x0 ? w[0] : x0;
				y0 = w[1] < y0 ? w[1] : y0;
				x1 = w[0] + w[2] > x1 ? w[0] + w[2] : x1;
				y1 = w[1] + w[3] > y1 ? w[1] + w[3] : y1;
			}
		}
		if (x1 >= x0 + 20 && y1 >= y0 + 20) {
			s_job.ax0 = x0 * W / 1000;
			s_job.ax1 = x1 * W / 1000;
			s_job.ay0 = y0 * H / 1000;
			s_job.ay1 = y1 * H / 1000;
		} else {
			s_job.ax0 = W / 3;
			s_job.ax1 = 2 * W / 3;
			s_job.ay0 = H / 3;
			s_job.ay1 = 2 * H / 3;
		}
		s_job.ax0 = s_job.ax0 < 3 ? 3 : s_job.ax0;
		s_job.ax1 = s_job.ax1 > W - 1 ? W - 1 : s_job.ax1;
	}'''),
# metadata
('''			uint16_t focus = (uint16_t)(s_isp_focus > 255 ? 255 : s_isp_focus);
			/* (mk_af.py) the lens code in force on a 0..255 scale; stable while no scan runs */
			uint32_t code = 0;
			unsigned bits = lv_cam_live_af_info(&code);
			if (bits != 0 && code != 0xffffffffu) {
				focus = (uint16_t)(code >> (bits - 8));
			}
			isp_put16(b, len, 0x018, bits != 0 && s_afs.phase != 0 ? 0 : 1);
			isp_put16(b, len, 0x01a, focus);''', '''			uint16_t focus = (uint16_t)(s_isp_focus > 255 ? 255 : s_isp_focus);
			/* (mk_af.py, mk_afios.py) the lens in force as iOS's position; stable while no scan runs */
			uint32_t code = 0;
			unsigned bits = lv_cam_live_af_info(&code);
			const bool scanning = bits != 0 && s_afs.phase != 0;
			if (bits != 0 && code != 0xffffffffu) {
				focus = (uint16_t)isp_af_pos(code);
			}
			uint64_t score = s_af_sharp;
			memcpy(b + 0x000, &score, len >= 8 ? 8 : 0);
			memcpy(b + 0x01c, &score, len >= 0x24 ? 8 : 0);
			isp_put16(b, len, 0x008, focus);
			isp_put16(b, len, 0x016, scanning && s_afs.oneshot ? 1 : 0);
			isp_put16(b, len, 0x018, scanning ? 0 : 1);
			isp_put16(b, len, 0x01a, focus);
			isp_put16(b, len, 0x1a8, scanning ? 1 : 0);
			isp_put16(b, len, 0x1ac, (uint16_t)s_afs.mode);
			isp_put32(b, len, 0xaa4, s_afs.mantag);
			isp_put32(b, len, 0xaa8, scanning ? 1 : 0);
			if (len > 0xaac) {
				b[0xaac] = (uint8_t)(s_afs.cont && !s_afs.manual);
			}
			isp_put16(b, len, 0xaca, (uint16_t)s_afs.lastpos);
			uint64_t ls = s_afs.lastscore;
			memcpy(b + 0xacc, &ls, len >= 0xad4 ? 8 : 0);
			isp_put32(b, len, 0xad8, s_afs.focustag);'''),
('''	PE_parse_boot_argn("lv_af", &s_af, sizeof(s_af));                /* (mk_af.py) */''',
 '''	PE_parse_boot_argn("lv_af", &s_af, sizeof(s_af));                /* (mk_af.py) */
	s_afs.cont = 1;                         /* (mk_afios.py) continuous AF until iOS switches it off */'''),
# commands
('''	case 0x602:
		isp_torch(0);
		what = "torch off";
		break;
	default:''', '''	case 0x602:
		isp_torch(0);
		what = "torch off";
		break;
	/* lavender (mk_afios.py): focus */
	case 0x407:
	case 0x8408:
	case 0x8415:
		s_afs.oneshot = 1;
		s_afs.manual = 0;
		if (op == 0x8415 && len >= 0x2c) {
			s_afs.hold = buf[0xd] != 0;
			memcpy(&s_afs.focustag, buf + 0x28, 4);
		} else {
			s_afs.hold = 0;
		}
		what = op == 0x407 ? "auto-focus now" : op == 0x8408 ? "peak-tracking focus" : "focus now";
		break;
	case 0x702:
		if (len >= 0x14) {
			s_afs.manual = 1;
			s_afs.oneshot = 0;
			s_afs.phase = 0;
			memcpy(&s_afs.mantag, buf + 0x10, 4);
			lv_cam_live_af(isp_af_code(buf[0xc]));
		}
		what = "manual focus";
		break;
	case 0x840f:
		if (len >= 0x10) {
			s_afs.cont = buf[0xc] != 0;
			if (s_afs.cont) {
				s_afs.manual = 0;
				s_afs.hold = 0;
			}
		}
		what = "continuous focus";
		break;
	case 0x8409:
		if (len >= 0x10) {
			s_afs.mode = buf[0xc] | (uint32_t)buf[0xd] << 8;
		}
		what = "focus mode";
		break;
	case 0x840a:
		isp_put16(buf, len, 0xc, (uint16_t)s_afs.mode);
		what = "focus mode get";
		break;
	case 0x8401:
		if (len >= 0x18 && a1 < 16) {
			if (memcmp(s_afs.win[a1], buf + 0x10, 8) != 0) {
				s_afs.winnew = 1;
			}
			memcpy(s_afs.win[a1], buf + 0x10, 8);
		}
		if (len >= 0x18) {
			uint16_t w[4];
			memcpy(w, buf + 0x10, 8);
			LOG("AF window %u: %u,%u %ux%u", a1, w[0], w[1], w[2], w[3]);
		}
		what = "focus window";
		break;
	case 0x8403:            /* the windows' weights: the end of a window set; a new region focuses again (tap to focus) */
		if (s_afs.winnew && !s_afs.manual && s_afs.lockv != 0) {
			s_afs.oneshot = 1;
			s_afs.hold = 0;
		}
		s_afs.winnew = 0;
		what = "focus window weights";
		break;
	case 0x703:
	case 0x709: {
		uint32_t code = 0;
		(void)lv_cam_live_af_info(&code);
		code = code == 0xffffffffu ? 0 : code;
		if (op == 0x703 && len > 0xc) {
			buf[0xc] = (uint8_t)isp_af_pos(code);
		} else {
			isp_put16(buf, len, 0xc, (uint16_t)code);
		}
		what = op == 0x703 ? "focus position get" : "focus DAC get";
		break;
	}
	default:'''),
])
print('ok')
