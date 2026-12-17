"""lavender: the AF finds the peak from three positions instead of a fine pass (patch 1499).

Each climb (iOS asks for one on every mode switch, tap and scene change) measured the locked code and its neighbours
a step away, then walked a fine pass across +-half a step in quarters: 8 positions, 0.8 s, the lens audible all
along; a first sweep 21-24 positions, 2.1-2.4 s ("the main camera takes long to focus" in Video, user test
2026-12-17). Near its peak the contrast curve is close to a parabola: from the best code and its two neighbours the
vertex is where the lens goes, locked at once. The coarse sweep ends the same way through a climb at half its step.
A climb of 3-4 positions now; the fine pass stays when a neighbour was not measured. lv_af_peak=0: as before.

usage: python mk_afpeak.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:70])
    s = s.replace(a, b)


sub('''	uint32_t setbox[4], lockw, rebase, zoomwait;    /* (mk_afzoom.py) the last window set's box; its width at the lock */
} s_afs;''', '''	uint32_t setbox[4], lockw, rebase, zoomwait;    /* (mk_afzoom.py) the last window set's box; its width at the lock */
	uint32_t pc[12], pv[12], pn;                    /* (mk_afpeak.py) the climb's positions and their sharpness */
} s_afs;
static uint32_t s_af_peak = 1;                  /* (mk_afpeak.py) lv_af_peak */''')

# record every climb position; at the stop, the vertex
sub('''	s_afs.positions++;
	bool first = s_afs.positions == 1;
	if (first || v * 100 > s_afs.bestv * 104) {''', '''	s_afs.positions++;
	bool first = s_afs.positions == 1;
	if (first) {
		s_afs.pn = 0;
	}
	if (s_afs.pn < 12) {                    /* (mk_afpeak.py) */
		s_afs.pc[s_afs.pn] = s_afs.code;
		s_afs.pv[s_afs.pn++] = v;
	}
	if (first || v * 100 > s_afs.bestv * 104) {''')
sub('''		/* the fine pass around the best: +-half the step in quarters of it */
		uint32_t st = s_afs.step;''', '''		/* (mk_afpeak.py) the best and both neighbours a step away measured: the parabola's vertex, locked */
		int64_t vm = -1, vp = -1, vb = -1;
		for (uint32_t i = 0; i < s_afs.pn; i++) {
			if (s_afs.pc[i] == s_afs.best) {
				vb = s_afs.pv[i] > vb ? s_afs.pv[i] : vb;
			} else if (s_afs.pc[i] + s_afs.step == s_afs.best) {
				vm = s_afs.pv[i];
			} else if (s_afs.pc[i] == s_afs.best + s_afs.step) {
				vp = s_afs.pv[i];
			}
		}
		const int64_t den = vm - 2 * vb + vp;
		if (s_af_peak != 0 && vm >= 0 && vp >= 0 && vb >= 0 && den < 0) {
			int64_t off = (int64_t)s_afs.step * (vm - vp) / (2 * den);
			const int64_t h = s_afs.step / 2;
			off = off < -h ? -h : off > h ? h : off;
			int64_t at = (int64_t)s_afs.best + off;
			at = at < 0 ? 0 : at > (int64_t)top ? top : at;
			s_afs.best = (uint32_t)at;
			s_afs.phase = 0;
			s_afs.lockv = s_afs.bestv;
			{
				uint32_t b[4];
				s_afs.lockw = isp_af_box(b) ? b[2] : 0;
			}
			s_afs.lockmean = mean;
			s_afs.drift = 0;
			s_afs.oneshot = 0;
			s_afs.lastpos = isp_af_pos(s_afs.best);
			s_afs.lastscore = s_afs.bestv;
			lv_cam_live_af(s_afs.best);
			uint64_t ns = 0;
			absolutetime_to_nanoseconds(mach_absolute_time() - s_afs.t0, &ns);
			LOG("AF locked at code %u (sharpness %u, %u positions, %llu ms, peak %+lld)", s_afs.best, s_afs.bestv,
			    s_afs.positions, ns / 1000000, off);
			return false;
		}
		/* the fine pass around the best: +-half the step in quarters of it */
		uint32_t st = s_afs.step;''')
# the coarse sweep: then a climb at half its step
sub('''		if (s_afs.phase == 1 && s_afs.step >= 8) {
			/* around the best in a quarter of the step */''', '''		if (s_afs.phase == 1 && s_afs.step >= 16 && s_af_peak != 0) {
			/* (mk_afpeak.py) a climb at half the step from the best */
			s_afs.phase = 3;
			s_afs.step /= 2;
			s_afs.lo = s_af_lo;
			s_afs.hi = s_af_hi;
			s_afs.code = s_afs.best;
			s_afs.bestv = 0;
			s_afs.falls = 0;
			s_afs.positions = 0;
			s_afs.dir = 1;
			s_afs.turned = 0;
			s_afs.wait = s_af_settle + 1;
			lv_cam_live_af(s_afs.code);
			return;
		}
		if (s_afs.phase == 1 && s_afs.step >= 8) {
			/* around the best in a quarter of the step */''')
sub('''	PE_parse_boot_argn("lv_af_settle", &s_af_settle, sizeof(s_af_settle));''',
    '''	PE_parse_boot_argn("lv_af_settle", &s_af_settle, sizeof(s_af_settle));
	PE_parse_boot_argn("lv_af_peak", &s_af_peak, sizeof(s_af_peak));       /* (mk_afpeak.py) */''')
open(p, 'w', newline='').write(s)
print('mk_afpeak: ok')
