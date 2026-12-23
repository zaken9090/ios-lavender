"""lavender: lv:shotarm N - the N-th frame after the next camera start stays on the panel for a screenshot (patch 1603).

A tool. The first pictures after a camera mode switch are on the panel for one frame; a screenshot asked from the
host comes hundreds of milliseconds later and never showed what the eye sees there (user report 2026-12-23: a
first frame "with artifacts", an upside-down front picture at Time-lapse -> Slo-mo). Now "lv:shotarm N" arms the
display: when the camera next starts, the N-th frame the display is given after that start is put on the panel
and the following ones wait (as they do while a screenshot goes out, mk_shotfreeze.py) until lv:shot has fetched
it, 8 s at most. N = 0: the frame that was on the panel when the first one after the start came.

"lv:shotms MS" does the same by time: the frame on the panel MS milliseconds after the next lv:tap is kept. (What
the user filmed at Photo -> Video, 0.4-0.6 s after the tap, comes before the new camera's start.)

usage: python mk_shotarm.py XNU_TREE   (after mk_nodisklog.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(tree + '/bsd/dev/sweet_usb.c', [(
    '''extern volatile int sweet_shot_busy;    /* lavender: mk_shotfreeze.py */
''',
    '''extern volatile int sweet_shot_busy;    /* lavender: mk_shotfreeze.py */
/* lavender (mk_shotarm.py): lv:shotarm N: frames still to let through after the next camera start, + 1 */
static volatile int lv_shot_arm, lv_shot_go;
static volatile uint32_t lv_shot_ms;            /* lv:shotms: armed for the next lv:tap */
static volatile uint64_t lv_shot_due;           /* the time from which the frame on the panel is kept */
static volatile int lv_shot_sent;               /* a screenshot has begun to go out since the frame was kept */
''', 1), (
    '''volatile int sweet_shot_busy;
''',
    '''volatile int sweet_shot_busy;
/* lavender (mk_shotarm.py) */
void lv_shot_cam_started(void);
void
lv_shot_cam_started(void)
{
	if (lv_shot_arm > 0) {
		lv_shot_go = 1;
	}
}
/* the display is about to put a frame on the panel; always 0 */
int lv_shot_frame(void);
int
lv_shot_frame(void)
{
	const uint64_t due = lv_shot_due;
	if (due != 0 && mach_absolute_time() >= due) {
		lv_shot_due = 0;
		sweet_shot_busy = 2;
		printf("LV USB: lv:shotms: the frame on the panel is kept for lv:shot\\n");
	}
	if (lv_shot_go && lv_shot_arm > 0 && --lv_shot_arm == 0) {
		lv_shot_go = 0;
		sweet_shot_busy = 2;
		printf("LV USB: lv:shotarm: the frame on the panel is kept for lv:shot\\n");
	}
	return 0;
}
''', 1), (
    '''	} else if (strcmp(cmd, "lv:shot") == 0) {
		ud.shot_pending = true;
''',
    '''	} else if (strncmp(cmd, "lv:shotms ", 10) == 0) {   /* lavender: mk_shotarm.py */
		uint32_t n = 0;
		for (const char *c = cmd + 10; *c >= '0' && *c <= '9'; c++) {
			n = n * 10 + (uint32_t)(*c - '0');
		}
		lv_shot_due = 0;
		lv_shot_ms = n;
		printf("LV USB: lv:shotms: the frame on the panel %u ms after the next tap will be kept\\n", n);
	} else if (strncmp(cmd, "lv:shotarm ", 11) == 0) {  /* lavender: mk_shotarm.py */
		int n = 0;
		for (const char *c = cmd + 11; *c >= '0' && *c <= '9'; c++) {
			n = n * 10 + (*c - '0');
		}
		lv_shot_go = 0;
		lv_shot_arm = n + 1;
		printf("LV USB: lv:shotarm: frame %d after the next camera start will be kept\\n", n);
	} else if (strcmp(cmd, "lv:shot") == 0) {
		ud.shot_pending = true;
''', 1), (
    '''		ud.shot_pending = false;
		if (ud_raw_pa != 0) {
''',
    '''		ud.shot_pending = false;
		lv_shot_sent = 1;                       /* (mk_shotarm.py) */
		if (ud_raw_pa != 0) {
''', 1), (
    '''	if (ud.shot_left == 0) {
		sweet_shot_busy = 0;            /* (the last piece has gone) */
		return false;
	}
''',
    '''	if (ud.shot_left == 0) {
		/* (mk_shotarm.py) a frame kept for a screenshot that has not been asked for yet stays kept */
		if (sweet_shot_busy != 2 || lv_shot_sent) {
			sweet_shot_busy = 0;            /* (the last piece has gone) */
		}
		lv_shot_sent = 0;
		return false;
	}
''', 1), (
    '''	} else if (strncmp(cmd, "lv:tap ", 7) == 0) {
		ud_touch(cmd + 7, false);
''',
    '''	} else if (strncmp(cmd, "lv:tap ", 7) == 0) {
		ud_touch(cmd + 7, false);
		if (lv_shot_ms != 0) {                  /* (mk_shotarm.py) */
			uint64_t d = 0;
			nanoseconds_to_absolutetime((uint64_t)lv_shot_ms * NSEC_PER_MSEC, &d);
			lv_shot_ms = 0;
			lv_shot_due = mach_absolute_time() + d;
		}
''', 1), (
    '''		sweet_shot_busy = freeze;
''',
    '''		sweet_shot_busy = sweet_shot_busy == 2 ? 2 : freeze;   /* (mk_shotarm.py: the kept frame stays kept) */
''', 1),
])

patch(tree + '/iokit/Kernel/arm/SweetFramebuffer.cpp', [(
    '''extern "C" volatile int sweet_shot_busy;           /* bsd/dev/sweet_usb.c (xnu/src/mk_shotfreeze.py) */
''',
    '''extern "C" volatile int sweet_shot_busy;           /* bsd/dev/sweet_usb.c (xnu/src/mk_shotfreeze.py) */
extern "C" int lv_shot_frame(void);                /* (mk_shotarm.py) */
''', 1), (
    '''for (int t = 0; sweet_shot_busy && t < 1500; t++) {''',
    '''for (int t = lv_shot_frame(); sweet_shot_busy && t < (sweet_shot_busy == 2 ? 4000 : 1500); t++) {''', 2),
])

patch(tree + '/iokit/Kernel/arm/LavenderIsp.cpp', [(
    '''extern "C" void lv_isp_start(void);
''',
    '''extern "C" void lv_isp_start(void);
extern "C" void lv_shot_cam_started(void);     /* bsd/dev/sweet_usb.c (mk_shotarm.py) */
''', 1), (
    '''		s_af_keep_left = s_af_keep_fr;          /* (mk_afkeep.py) */
''',
    '''		s_af_keep_left = s_af_keep_fr;          /* (mk_afkeep.py) */
		lv_shot_cam_started();                  /* (mk_shotarm.py) */
''', 1),
])
print('mk_shotarm: ok')
