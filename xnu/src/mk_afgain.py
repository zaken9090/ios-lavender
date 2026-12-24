"""lavender: the focus kept at a camera start also when the mode's picture is another one (patch 1606).

1599 answers the focus request iOS sends at every camera start without a lens move when the picture is as sharp as
it was at the lock. The sharpness is a number of the mode's picture, though: the same scene at the same lens place
measures a fifth less in Video (2000 x 1116) and in Portrait (1504 x 1132) than in Photo (1664 x 1244). So Photo
to Video and Photo to Portrait always climbed - three lens jumps of 32 codes that end where they began, at every
such change of mode - and the way back was kept only because the rule allows twice as much upwards. And a new
session's first focus windows were compared with the last session's: Portrait's against Photo's look like a zoom,
so every start between the two was kept and then climbed as "zoomed" 15 frames later. (Tour Photo <-> Video x4,
Photo <-> Portrait x3, run q22e42: the lens moved at 13 of 17 starts.)

New: a gain for each picture size, learned from the climbs themselves. A climb that starts at the locked code in
another picture than the lock's, with the brightness as it was, and ends within lv_af_gain_codes (8) codes of its
start has shown the scene unchanged and in focus: the sharpness measured at its start against the lock's is the
ratio of the two pictures. From then on a start in a picture with a known gain compares like with like, and a
kept start takes over the lock's numbers in its own picture (sharpness, brightness, window width). The first
change between two modes after a boot still climbs once. A session's first window set, and a later one about the
same middle (Portrait sends a second, smaller set), in the first lv_af_keep_fr frames of a start without a tap
are the mode's own: the lock's window width is theirs and its sharpness is measured anew in them, the lens stays.
lv_af_gain=0: as before. The log tells "AF gain ..." when one is learned and "(from WxH: expected N)" at a kept
start. Tour as above: the lens moved at 13 of 17 starts before (run q22e42).

usage: python mk_afgain.py XNU_TREE   (after mk_aftap.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


KEEP_OLD = '''		if (s_af_keep != 0 && s_af_keep_left != 0 && s_afs.lockv != 0 && code == s_afs.best && km >= -25 && km <= 25 &&
		    (uint64_t)v * 100 >= (uint64_t)s_afs.lockv * (100 - (s_af_keep > 90 ? 90 : s_af_keep)) &&
		    (uint64_t)v * 100 <= (uint64_t)s_afs.lockv * (100 + 2 * s_af_keep)) {
			/* (mk_afkeep.py) as sharp as at the lock: the request is answered, the lens stays */
			s_afs.oneshot = 0;
			s_afs.drift = 0;
			s_afs.lastpos = isp_af_pos(s_afs.best);
			s_afs.lastscore = v;
			LOG("AF kept at code %u (asked by iOS %u frames after the start: sharpness %u, at the lock %u)", s_afs.best,
			    s_af_keep_fr - s_af_keep_left, v, s_afs.lockv);
			return;
		}
		s_af_keep_left = 0;                     /* (mk_aftap.py) the start's keeping ends with its first climb */
'''

KEEP_NEW = '''		/* (mk_afgain.py) the lock's sharpness as this picture would measure it */
		const bool other = s_af_gain_on != 0 && s_afs.lockkey != 0 && s_af_key != 0 && s_af_key != s_afs.lockkey;
		const uint32_t gl = other ? isp_af_gain(s_afs.lockkey) : 0, gn = other ? isp_af_gain(s_af_key) : 0;
		const uint64_t ref = gl != 0 && gn != 0 ? (uint64_t)s_afs.lockv * gl / gn : s_afs.lockv;
		if (s_af_keep != 0 && s_af_keep_left != 0 && s_afs.lockv != 0 && code == s_afs.best && km >= -25 && km <= 25 &&
		    (uint64_t)v * 100 >= ref * (100 - (s_af_keep > 90 ? 90 : s_af_keep)) &&
		    (uint64_t)v * 100 <= ref * (100 + 2 * s_af_keep)) {
			/* (mk_afkeep.py) as sharp as at the lock: the request is answered, the lens stays */
			s_afs.oneshot = 0;
			s_afs.drift = 0;
			s_afs.lastpos = isp_af_pos(s_afs.best);
			s_afs.lastscore = v;
			if (other) {
				uint32_t b[4];
				LOG("AF kept at code %u (asked by iOS %u frames after the start: sharpness %u, at the lock %u; from %ux%u: "
				    "expected %llu)", s_afs.best, s_af_keep_fr - s_af_keep_left, v, s_afs.lockv, s_afs.lockkey >> 16,
				    s_afs.lockkey & 0xffff, ref);
				/* (mk_afgain.py) the lock's numbers in this picture from here on */
				s_afs.lockv = v != 0 ? v : 1;
				s_afs.lockmean = mean;
				s_afs.lockw = isp_af_box(b) ? b[2] : 0;
				s_afs.lockkey = s_af_key;
				return;
			}
			LOG("AF kept at code %u (asked by iOS %u frames after the start: sharpness %u, at the lock %u)", s_afs.best,
			    s_af_keep_fr - s_af_keep_left, v, s_afs.lockv);
			return;
		}
		s_af_learn.from = 0;
		if (other && s_af_keep != 0 && s_af_keep_left != 0 && s_afs.lockv != 0 && code == s_afs.best && km >= -25 && km <= 25 &&
		    v != 0) {
			/* (mk_afgain.py) the climb will tell whether the lens was in its place: then these two are the ratio */
			s_af_learn.from = s_afs.lockkey;
			s_af_learn.to = s_af_key;
			s_af_learn.fromv = s_afs.lockv;
			s_af_learn.tov = v;
			s_af_learn.code = code;
		}
		s_af_keep_left = 0;                     /* (mk_aftap.py) the start's keeping ends with its first climb */
'''

patch(tree + '/iokit/Kernel/arm/LavenderIsp.cpp', [(
    '''	uint32_t pc[12], pv[12], pn;                    /* (mk_afpeak.py) the climb's positions and their sharpness */
} s_afs;
''',
    '''	uint32_t pc[12], pv[12], pn;                    /* (mk_afpeak.py) the climb's positions and their sharpness */
	uint32_t lockkey;                               /* (mk_afgain.py) the picture the lock's sharpness was measured in */
} s_afs;
''', 1), (
    '''static volatile uint32_t s_af_asked;    /* (mk_aftap.py) a focus request has come since the camera's start */
''',
    '''static volatile uint32_t s_af_asked;    /* (mk_aftap.py) a focus request has come since the camera's start */
/*
 * (mk_afgain.py) the sharpness is a number of the mode's picture: s_af_key is the picture the last one was measured
 * in (width << 16 | height), s_af_gains what makes two pictures' numbers comparable (sharpness x gain / 4096), learned
 * from climbs that end where they began (s_af_learn: the lock's picture and sharpness, this picture's at the start).
 * lv_af_gain=0: off; lv_af_gain_codes: how near its start such a climb has to end.
 */
static uint32_t s_af_gain_on = 1, s_af_gain_codes = 8;
static volatile uint32_t s_af_key;
static volatile uint32_t s_af_firstset; /* no window set has come since the camera's start */
static volatile uint32_t s_af_own_left; /* frames left in which window sets are the mode's own (no tap since the start) */
static struct {
	uint32_t key, gain;
} s_af_gains[12];
static struct {
	uint32_t from, to, fromv, tov, code;
} s_af_learn;

static uint32_t
isp_af_gain(uint32_t key)
{
	for (unsigned i = 0; i < 12; i++) {
		if (s_af_gains[i].key == key) {
			return s_af_gains[i].gain;
		}
	}
	return 0;
}

static void
isp_af_gain_set(uint32_t key, uint32_t gain)
{
	static unsigned next;
	unsigned at = 12;
	for (unsigned i = 0; i < 12; i++) {
		if (s_af_gains[i].key == key) {
			at = i;
			break;
		}
		if (at == 12 && s_af_gains[i].key == 0) {
			at = i;
		}
	}
	if (at == 12) {
		at = next++ % 12;
	}
	s_af_gains[at].key = key;
	s_af_gains[at].gain = gain;
}

/* a climb has locked at "best": when it began at the locked code in another picture and ended there, the ratio */
static void
isp_af_gain_learn(uint32_t best)
{
	const uint32_t d = best > s_af_learn.code ? best - s_af_learn.code : s_af_learn.code - best;
	if (s_af_learn.from == 0 || s_af_learn.to != s_af_key || s_af_learn.tov == 0 || s_af_learn.fromv == 0) {
		s_af_learn.from = 0;
		return;
	}
	if (d <= s_af_gain_codes) {
		uint32_t gf = isp_af_gain(s_af_learn.from);
		const uint32_t old = isp_af_gain(s_af_learn.to);
		if (gf == 0) {
			gf = old != 0 ? (uint32_t)((uint64_t)old * s_af_learn.tov / s_af_learn.fromv) : 4096;
			gf = gf < 256 ? 256 : gf > 65536 ? 65536 : gf;
			isp_af_gain_set(s_af_learn.from, gf);
		}
		uint64_t g = (uint64_t)gf * s_af_learn.fromv / s_af_learn.tov;
		g = g < 256 ? 256 : g > 65536 ? 65536 : g;
		if (old != 0) {
			g = (g + old) / 2;              /* (the scene's share of the ratio evens out) */
		}
		isp_af_gain_set(s_af_learn.to, (uint32_t)g);
		LOG("AF gain: %ux%u measures %u where %ux%u measured %u (the climb ended %u codes from its start): gains %u and %llu "
		    "of 4096", s_af_learn.to >> 16, s_af_learn.to & 0xffff, s_af_learn.tov, s_af_learn.from >> 16,
		    s_af_learn.from & 0xffff, s_af_learn.fromv, d, gf, g);
	}
	s_af_learn.from = 0;
}
''', 1), (
    '''			s_afs.best = (uint32_t)at;
			s_afs.phase = 0;
			s_afs.lockv = s_afs.bestv;
''',
    '''			s_afs.best = (uint32_t)at;
			s_afs.phase = 0;
			s_afs.lockv = s_afs.bestv;
			s_afs.lockkey = s_af_key;               /* (mk_afgain.py) */
			isp_af_gain_learn(s_afs.best);
''', 1), (
    '''		} else {
			s_afs.phase = 0;
			s_afs.lockv = s_afs.bestv;
''',
    '''		} else {
			s_afs.phase = 0;
			s_afs.lockv = s_afs.bestv;
			s_afs.lockkey = s_af_key;               /* (mk_afgain.py) */
			s_af_learn.from = 0;
''', 1), (
    '''		if (--s_afs.rebase == 0) {
			s_afs.lockv = v != 0 ? v : 1;
		}
''',
    '''		if (--s_afs.rebase == 0) {
			s_afs.lockv = v != 0 ? v : 1;
			s_afs.lockkey = s_af_key;               /* (mk_afgain.py) */
		}
''', 1), (KEEP_OLD, KEEP_NEW, 1), (
    '''		s_af_sharp = (uint32_t)MIN(asum * 16384 / (my * my) / an * 64, 0xffffffffull);
''',
    '''		s_af_sharp = (uint32_t)MIN(asum * 16384 / (my * my) / an * 64, 0xffffffffull);
		s_af_key = W << 16 | (H & 0xffff);      /* (mk_afgain.py) the picture it is a number of */
''', 1), (
    '''	PE_parse_boot_argn("lv_af_keep_fr", &s_af_keep_fr, sizeof(s_af_keep_fr));
''',
    '''	PE_parse_boot_argn("lv_af_keep_fr", &s_af_keep_fr, sizeof(s_af_keep_fr));
	PE_parse_boot_argn("lv_af_gain", &s_af_gain_on, sizeof(s_af_gain_on));  /* (mk_afgain.py) */
	PE_parse_boot_argn("lv_af_gain_codes", &s_af_gain_codes, sizeof(s_af_gain_codes));
''', 1), (
    '''			const bool zoom = isp_af_zoomed();      /* lavender (mk_afzoom.py) */
			if (s_afs.manual || s_afs.lockv == 0) {
				;
			} else if (zoom && s_af_zoomkeep != 0) {
''',
    '''			const bool zoom = isp_af_zoomed();      /* lavender (mk_afzoom.py) */
			/*
			 * (mk_afgain.py) a session's first windows, and others about the same middle while the start is young,
			 * are the mode's own, not a zoom and not a tap: the lock's sharpness is measured anew in them
			 */
			const bool own = s_af_gain_on != 0 && s_af_own_left != 0 && (s_af_firstset != 0 || zoom);
			if (s_afs.manual || s_afs.lockv == 0) {
				;
			} else if (own) {
				uint32_t b[4];
				s_afs.lockw = isp_af_box(b) ? b[2] : 0;
				s_afs.rebase = 4;
				s_afs.zoomwait = 0;
			} else if (zoom && s_af_zoomkeep != 0) {
''', 1), (
    '''		s_afs.winnew = 0;
		what = "focus window weights";
''',
    '''		s_afs.winnew = 0;
		s_af_firstset = 0;                      /* (mk_afgain.py) */
		what = "focus window weights";
''', 1), (
    '''		s_af_asked = 0;                         /* (mk_aftap.py) */
''',
    '''		s_af_asked = 0;                         /* (mk_aftap.py) */
		s_af_firstset = 1;                      /* (mk_afgain.py) */
		s_af_own_left = s_af_keep_fr;
''', 1), (
    '''	if (s_af_keep_left != 0) {              /* (mk_afkeep.py) frames since the camera's start */
		s_af_keep_left--;
	}
''',
    '''	if (s_af_keep_left != 0) {              /* (mk_afkeep.py) frames since the camera's start */
		s_af_keep_left--;
	}
	if (s_af_own_left != 0) {               /* (mk_afgain.py) */
		s_af_own_left--;
	}
''', 1), (
    '''				s_af_keep_left = 0;             /* (mk_aftap.py) a tap: the lens is to look for the best place */
''',
    '''				s_af_keep_left = 0;             /* (mk_aftap.py) a tap: the lens is to look for the best place */
				s_af_own_left = 0;              /* (mk_afgain.py) */
''', 1),
])
print('mk_afgain: ok')
