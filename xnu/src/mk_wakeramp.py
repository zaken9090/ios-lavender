"""lavender: on waking the backlight stays dark until iOS's new frame, then fades in (patch 1311).

On display on iOS draws the lock screen's first frame 330-570 ms later (patch 1310 waits for it),
and that frame is the start of its own wake animation: the wallpaper through a colour matrix at 0,
a dark picture. backboardd, SpringBoard and CollectionsPoster then wait ~200 ms (a designed pause,
not CPU: runs wf3x, wb1) before the animation brightens it. The WLED went to the full level at
display on, so the panel showed dark -> that held dark frame -> bright: the blink users saw. On an
iPhone the panel's own power-up hides that pause.

Now display on leaves the WLED at 0 (the panel still sleeps out as before). The lv_wakeramp_frame-th
new frame after display on (or patch 1310's timeout, or 1.5 s) starts a thread call that raises the
WLED to the level iOS set in lv_wakeramp_ms (quadratic steps every ~16 ms), reading iOS's level at
every step. blWork leaves the WLED alone while the ramp runs; at the end it sends any later level.
A display change and a ramp step never overlap (lv_ramp_lock); display off stops the ramp.

boot-args: lv_wakeramp_ms=250 (0 = the full level at display on, as before), lv_wakeramp_frame=1.
Needs lv_wakefresh (patch 1310) on.

usage: python mk_wakeramp.py XNU_TREE   (after mk_wakefresh.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


# --- statics and the ramp, after the wake helpers of patch 1310 ---
rep('''static bool
lv_wake_say(void)
{
	if (lv_wakelog_left <= 0) {
		return false;
	}
	lv_wakelog_left--;
	return true;
}
''', '''static bool
lv_wake_say(void)
{
	if (lv_wakelog_left <= 0) {
		return false;
	}
	lv_wakelog_left--;
	return true;
}

/* lavender: lv_wakeramp (xnu/src/mk_wakeramp.py) */
static int lv_wakeramp_ms = -1, lv_wakeramp_frame = 1;
static volatile int lv_ramp_state;      /* 0 none, 1 dark until a new frame, 2 fading in */
static int lv_ramp_frames;              /* new frames since display on */
static uint64_t lv_ramp_deadline;       /* no frames by then: fade in anyway */
static thread_call_t lv_ramp_call;
static IOLock *lv_ramp_lock;            /* a ramp step and a display change never overlap */

static void
lv_ramp_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	uint32_t steps = (uint32_t)lv_wakeramp_ms / 16;
	if (steps < 1) {
		steps = 1;
	}
	uint32_t level = 0;
	if (lv_wakelog) {
		IOLog("LV WAKE +%u ms: backlight fades in, %u steps\\n", lv_wake_ms(), steps);
	}
	for (uint32_t i = 1; i <= steps; i++) {
		IOLockLock(lv_ramp_lock);
		IOLockLock(fb->fLock);
		bool go = lv_ramp_state == 2 && !fb->fPowerOff;
		uint32_t target = fb->fBlLevel;
		IOLockUnlock(fb->fLock);
		if (go) {
			level = (uint32_t)((uint64_t)target * i * i / ((uint64_t)steps * steps));
			if (level < 1) {
				level = 1;
			}
			fb->fBlSent = level;
			fb->setPanelLevel(level);
		}
		IOLockUnlock(lv_ramp_lock);
		if (!go) {
			if (lv_wakelog) {
				IOLog("LV WAKE +%u ms: backlight fade stopped at step %u\\n", lv_wake_ms(), i);
			}
			return;
		}
		if (i < steps) {
			IOSleep((uint32_t)lv_wakeramp_ms / steps);
		}
	}
	IOLockLock(fb->fLock);
	if (lv_ramp_state == 2) {
		lv_ramp_state = 0;
	}
	IOLockUnlock(fb->fLock);
	if (fb->fBlCall != NULL) {
		thread_call_enter(fb->fBlCall);         /* a level iOS set meanwhile */
	}
	if (lv_wakelog) {
		IOLog("LV WAKE +%u ms: backlight at %#x\\n", lv_wake_ms(), level);
	}
}

static void
lv_ramp_init(AppleCLCD *fb)
{
	if (lv_wakeramp_ms < 0) {
		lv_wakeramp_ms = 250;
		PE_parse_boot_argn("lv_wakeramp_ms", &lv_wakeramp_ms, sizeof(lv_wakeramp_ms));
		PE_parse_boot_argn("lv_wakeramp_frame", &lv_wakeramp_frame, sizeof(lv_wakeramp_frame));
		if (lv_wakeramp_frame < 1) {
			lv_wakeramp_frame = 1;
		}
	}
	if (lv_ramp_lock == NULL) {
		lv_ramp_lock = IOLockAlloc();
	}
	if (lv_ramp_call == NULL) {
		lv_ramp_call = thread_call_allocate(lv_ramp_work, fb);
	}
}

/* a new frame since display on (force: none came in time): the fade starts */
static void
lv_ramp_frame(bool force)
{
	if (lv_ramp_state != 1 || lv_ramp_call == NULL) {
		return;
	}
	if (!force && ++lv_ramp_frames < lv_wakeramp_frame) {
		return;
	}
	lv_ramp_state = 2;
	thread_call_enter(lv_ramp_call);
}
''')

# --- vsyncFired: patch 1310's timeout, and the ramp's own deadline ---
rep('''		lv_wake_wait = 0;               /* lavender: no frame since display on: the pending one after all */
		fb->fDirty = true;
''', '''		lv_wake_wait = 0;               /* lavender: no frame since display on: the pending one after all */
		fb->fDirty = true;
		lv_ramp_frame(true);            /* lavender: mk_wakeramp.py */
''')
rep('''	bool flush = fb->fDirty && (count % fb->fFlushTicks) == 0;
''', '''	if (lv_ramp_state == 1 && now > lv_ramp_deadline) {
		lv_ramp_frame(true);            /* lavender (mk_wakeramp.py): no frames: light the panel anyway */
	}
	bool flush = fb->fDirty && (count % fb->fFlushTicks) == 0;
''')

# --- new frames ---
rep('''		lv_wake_wait = 0;                               /* lavender: mk_wakefresh.py */
''', '''		lv_wake_wait = 0;                               /* lavender: mk_wakefresh.py */
		lv_ramp_frame(false);                           /* lavender: mk_wakeramp.py */
''')
rep('''		lv_wake_wait = 0;                       /* lavender: mk_wakefresh.py */
''', '''		lv_wake_wait = 0;                       /* lavender: mk_wakefresh.py */
		lv_ramp_frame(false);                   /* lavender: mk_wakeramp.py */
''')

# --- blWork: the ramp owns the WLED while it runs ---
rep('''	uint32_t level = fb->fBlLevel;
	bool off = fb->fPowerOff;
	IOLockUnlock(fb->fLock);
	if (!off && level != fb->fBlSent) {''', '''	uint32_t level = fb->fBlLevel;
	bool off = fb->fPowerOff;
	bool ramp = lv_ramp_state != 0;         /* lavender: mk_wakeramp.py */
	IOLockUnlock(fb->fLock);
	if (!off && !ramp && level != fb->fBlSent) {''')

# --- the display change ---
rep('''			IOLockLock(fFB->fLock);
			bool changed = off != fFB->fPowerOff;''', '''			lv_ramp_init(fFB);                      /* lavender: mk_wakeramp.py */
			bool ramp = false;
			IOLockLock(fFB->fLock);
			bool changed = off != fFB->fPowerOff;''')
rep('''					lv_wake_wait = lv_wake_t0 + wait;
				}
''', '''					lv_wake_wait = lv_wake_t0 + wait;
				}
				/* lavender (mk_wakeramp.py): on: dark until a new frame, then a fade in */
				lv_ramp_state = 0;
				lv_ramp_frames = 0;
				if (!off && lv_wakefresh && lv_wakeramp_ms > 0 && lv_ramp_call != NULL && lv_ramp_lock != NULL) {
					uint64_t wait = 0;
					nanoseconds_to_absolutetime(((uint64_t)lv_wakefresh_ms + 500) * 1000000ull, &wait);
					lv_ramp_deadline = lv_wake_t0 + wait;
					lv_ramp_state = 1;
					ramp = true;
				}
''')
rep('''				if (off) {
					fFB->setPanelOn(false);
					lavender_ddr_screen(false);     /* lavender: mk_ddrscreen.py */
				} else {
					lavender_ddr_screen(true);
					fFB->setPanelOn(true);
					fFB->fBlSent = level;
					fFB->setPanelLevel(level);
				}''', '''				if (lv_ramp_lock != NULL) {
					IOLockLock(lv_ramp_lock);       /* lavender: mk_wakeramp.py */
				}
				if (off) {
					fFB->setPanelOn(false);
					lavender_ddr_screen(false);     /* lavender: mk_ddrscreen.py */
				} else if (ramp) {
					lavender_ddr_screen(true);
					fFB->setPanelOn(true);
					if (lv_ramp_state == 1) {
						fFB->fBlSent = 0;       /* lavender (mk_wakeramp.py): the WLED stays at 0 for now */
					}
					if (lv_wakelog) {
						IOLog("LV WAKE +%u ms: panel on, backlight dark until a new frame\\n", lv_wake_ms());
					}
				} else {
					lavender_ddr_screen(true);
					fFB->setPanelOn(true);
					fFB->fBlSent = level;
					fFB->setPanelLevel(level);
				}
				if (lv_ramp_lock != NULL) {
					IOLockUnlock(lv_ramp_lock);
				}''')

open(path, 'w', newline='\n').write(s)
print('ok')
