"""lavender: no focus search while the user zooms (patch 1482).

The zoom is digital, but iOS narrows its grid of focus windows with every step of it, and the driver took any new window
set for a tap to focus: the lens searched without a pause while the zoom dial moved (run mz1217a: four climbs in 3 s, all
back to codes 656-688) - heard, and seen as a breathing picture. A set with the same middle and the same shape as the one
before is a zoom now: the lens stays and the sharpness to compare with is taken anew in the new windows. Half a second
after the last such set, one climb if the windows are 1.5 times narrower or wider than at the last lock. Anything else is a
tap to focus as before. Boot-arg lv_af_zoomkeep=0: the old way.

usage: python mk_afzoom.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''	uint16_t win[16][4];
} s_afs;
''', '''	uint16_t win[16][4];
	uint32_t setbox[4], lockw, rebase, zoomwait;    /* (mk_afzoom.py) the last window set's box; its width at the lock */
} s_afs;
static uint32_t s_af_zoomkeep = 1;      /* lavender (mk_afzoom.py): lv_af_zoomkeep */

/* lavender (mk_afzoom.py): the box around iOS's focus windows, x, y, w, h of 1000; false: no windows */
static bool
isp_af_box(uint32_t *b)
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
	if (x1 < x0 + 20 || y1 < y0 + 20) {
		return false;
	}
	b[0] = x0;
	b[1] = y0;
	b[2] = x1 - x0;
	b[3] = y1 - y0;
	return true;
}

/* a complete window set came: true when it is the last one about the same middle in the same shape (a zoom) */
static bool
isp_af_zoomed(void)
{
	uint32_t b[4], *o = s_afs.setbox;
	if (!isp_af_box(b)) {
		o[2] = 0;
		return false;
	}
	const int dx = (int)(2 * b[0] + b[2]) - (int)(2 * o[0] + o[2]), dy = (int)(2 * b[1] + b[3]) - (int)(2 * o[1] + o[3]);
	const int as = (int)(b[2] * o[3]), bs = (int)(o[2] * b[3]), da = as > bs ? as - bs : bs - as;
	const bool zoom = o[2] != 0 && dx <= 20 && dx >= -20 && dy <= 20 && dy >= -20 && da * 10 < as;
	memcpy(o, b, sizeof(b));
	return zoom;
}
''')
sub('''	if (s_afs.phase == 0 && s_afs.oneshot) {
''', '''	if (s_afs.phase == 0 && s_afs.rebase != 0 && !s_afs.oneshot) {  /* lavender (mk_afzoom.py): the windows are new */
		s_afs.drift = 0;
		if (--s_afs.rebase == 0) {
			s_afs.lockv = v != 0 ? v : 1;
		}
		return;
	}
	if (s_afs.phase == 0 && s_afs.zoomwait != 0 && !s_afs.oneshot && --s_afs.zoomwait == 0 && s_afs.cont &&
	    !s_afs.manual && !s_afs.hold) {
		const uint32_t w = s_afs.setbox[2], lw = s_afs.lockw;
		if (w != 0 && lw != 0 && (w * 3 < lw * 2 || lw * 3 < w * 2)) {
			isp_af_rescan("zoomed", mean);
			return;
		}
	}
	if (s_afs.phase == 0 && s_afs.oneshot) {
''')
sub('''			s_afs.lockv = s_afs.bestv;
''', '''			s_afs.lockv = s_afs.bestv;
			{                       /* lavender (mk_afzoom.py) */
				uint32_t b[4];
				s_afs.lockw = isp_af_box(b) ? b[2] : 0;
			}
''')
sub('''		if (s_afs.winnew && !s_afs.manual && s_afs.lockv != 0) {
			s_afs.oneshot = 1;
			s_afs.hold = 0;
		}
''', '''		if (s_afs.winnew) {
			const bool zoom = isp_af_zoomed();      /* lavender (mk_afzoom.py) */
			if (s_afs.manual || s_afs.lockv == 0) {
				;
			} else if (zoom && s_af_zoomkeep != 0) {
				s_afs.rebase = 4;
				s_afs.zoomwait = 15;
			} else {
				s_afs.oneshot = 1;
				s_afs.hold = 0;
			}
		}
''')
sub('''	PE_parse_boot_argn("lv_af_minluma", &s_af_minluma, sizeof(s_af_minluma));       /* (mk_afdark.py) */
''', '''	PE_parse_boot_argn("lv_af_minluma", &s_af_minluma, sizeof(s_af_minluma));       /* (mk_afdark.py) */
	PE_parse_boot_argn("lv_af_zoomkeep", &s_af_zoomkeep, sizeof(s_af_zoomkeep));    /* (mk_afzoom.py) */
''')
open(p, 'w', newline='\n').write(s)
print('mk_afzoom: ok')
