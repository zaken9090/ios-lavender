"""lavender: autofocus searches near where the lens is first - fewer, smaller moves (patch 1462).

The user heard the lens move all the time (2026-12-15; "an iPhone's is never heard"). Their session: 36 scans in a
few minutes, 33 of them asked by iOS (FocusNow, new AF windows at every mode switch and camera start), each a sweep
of the whole range (codes 64..960 in steps of 64, then a fine pass): 14-20 lens positions and 1.4-2 s a scan.

Now (lv_af_local=1, default) a scan once the lens has been locked is a hill climb from the locked code: the sharpness
there, then steps of half lv_af_step (32 codes) while it rises, the other way if the first step does not rise, then
the fine pass over +-16 codes in steps of 8 around the best; 4-8 positions, all close together. A whole sweep runs
only at the first scan of a camera start, or when the climb ends far below the sharpness locked before (less than
30 %: the subject is elsewhere). lv_af_local=0: every scan sweeps, as before.

usage: python mk_aflocal.py XNU_TREE    (after mk_afrate.py / mk_actwait.py)
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (old[:80], s.count(old))
    s = s.replace(old, new)


sub('''	int phase;                      /* 0 idle (locked), 1 coarse scan, 2 fine scan */''',
    '''	int phase;                      /* 0 idle (locked), 1 coarse scan, 2 fine scan, 3 climb (mk_aflocal.py) */
	int dir, turned;                /* (mk_aflocal.py) the climb's direction, and whether it turned already */''')

sub('''/* one preview frame: the scan's next step, or the watch for a changed scene */
static void
isp_af_frame(uint32_t mean)''', '''/* (mk_aflocal.py) a climb from the locked code; a whole sweep before the first lock or with lv_af_local=0 */
static uint32_t s_af_local = 1;

static void
isp_af_rescan(const char *why, uint32_t mean)
{
	if (s_af_local == 0 || s_afs.lockv == 0) {
		isp_af_scan(why, mean);
		return;
	}
	uint32_t st = (s_af_step ? s_af_step : 64) / 2;
	s_afs.phase = 3;
	s_afs.step = st < 8 ? 8 : st;
	s_afs.lo = s_af_lo;
	s_afs.hi = s_af_hi;
	s_afs.code = s_afs.best;                /* where the lens is locked: its sharpness now first */
	s_afs.wait = s_af_settle + 1;
	s_afs.bestv = 0;
	s_afs.falls = 0;
	s_afs.positions = 0;
	s_afs.dir = 1;
	s_afs.turned = 0;
	s_afs.t0 = mach_absolute_time();
	lv_cam_live_af(s_afs.code);
	LOG("AF climb (%s): from code %u, step %u, mean luma %u", why, s_afs.code, s_afs.step, mean);
}

/* (mk_aflocal.py) one position of the climb; true: the climb goes on (the lens moved) */
static bool
isp_af_climb(uint32_t v, uint32_t mean, unsigned bits)
{
	uint32_t top = s_afs.hi < (1u << bits) - 1 ? s_afs.hi : (1u << bits) - 1;
	s_afs.positions++;
	bool first = s_afs.positions == 1;
	if (first || v * 100 > s_afs.bestv * 104) {
		s_afs.bestv = v;
		s_afs.best = s_afs.code;
		s_afs.falls = 0;
	} else if (v * 100 < s_afs.bestv * 96) {
		s_afs.falls++;
	}
	if (s_af_log_n++ < s_af_log) {
		LOG("AF climb code %u: sharpness %u (best %u at %u)", s_afs.code, v, s_afs.bestv, s_afs.best);
	}
	int64_t next = (int64_t)s_afs.code + s_afs.dir * (int64_t)s_afs.step;
	bool edge = next < (int64_t)s_afs.lo || next > (int64_t)top;
	bool stop = s_afs.positions >= 12;
	if (!first && s_afs.best != s_afs.code && (s_afs.falls >= 1 || edge)) {
		/* past the peak (or at the end of the range) */
		if (!s_afs.turned && s_afs.positions == 2) {
			/* the first step went down: the other way from the start */
			s_afs.turned = 1;
			s_afs.dir = -s_afs.dir;
			next = (int64_t)s_afs.best + s_afs.dir * (int64_t)s_afs.step;
			edge = next < (int64_t)s_afs.lo || next > (int64_t)top;
			s_afs.falls = 0;
			if (!edge) {
				s_afs.code = (uint32_t)next;
				s_afs.wait = s_af_settle + 1;
				lv_cam_live_af(s_afs.code);
				return true;
			}
		}
		stop = true;
	} else if (!first && s_afs.best == s_afs.code && edge) {
		stop = true;
	}
	if (stop) {
		if (s_afs.bestv * 10 < s_afs.lockv * 3) {
			/* far below what was locked before: the subject is elsewhere, the whole range */
			isp_af_scan("climb found little", mean);
			return true;
		}
		/* the fine pass around the best: +-half the step in quarters of it */
		uint32_t st = s_afs.step;
		s_afs.phase = 2;
		s_afs.lo = s_afs.best > st / 2 ? s_afs.best - st / 2 : 0;
		s_afs.hi = s_afs.best + st / 2;
		s_afs.step = st / 4 ? st / 4 : 1;
		s_afs.falls = 0;
		s_afs.bestv = 0;
		s_afs.code = s_afs.lo;
		s_afs.wait = s_af_settle + 1;
		lv_cam_live_af(s_afs.code);
		return true;
	}
	s_afs.code = (uint32_t)next;
	s_afs.wait = s_af_settle + 1;
	lv_cam_live_af(s_afs.code);
	return true;
}

/* one preview frame: the scan's next step, or the watch for a changed scene */
static void
isp_af_frame(uint32_t mean)''')

sub('''		isp_af_scan("asked by iOS", mean);      /* (mk_afios.py) */''',
    '''		isp_af_rescan("asked by iOS", mean);    /* (mk_afios.py; mk_aflocal.py: a climb once locked) */''')
sub('''			isp_af_scan(v * 10 < s_afs.lockv * 6 ? "sharpness fell" : "brightness changed", mean);''',
    '''			isp_af_rescan(v * 10 < s_afs.lockv * 6 ? "sharpness fell" : "brightness changed", mean);''')

sub('''	s_afs.positions++;
	if (v > s_afs.bestv) {''', '''	if (s_afs.phase == 3) {                 /* (mk_aflocal.py) */
		(void)isp_af_climb(v, mean, bits);
		return;
	}
	s_afs.positions++;
	if (v > s_afs.bestv) {''')

sub('''	PE_parse_boot_argn("lv_af_log", &s_af_log, sizeof(s_af_log));''',
    '''	PE_parse_boot_argn("lv_af_log", &s_af_log, sizeof(s_af_log));
	PE_parse_boot_argn("lv_af_local", &s_af_local, sizeof(s_af_local));     /* (mk_aflocal.py) */''')

open(p, 'w', newline='\n').write(s)
print('mk_aflocal: ok')
