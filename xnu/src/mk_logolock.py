"""lavender: the first lock screen after the boot logo stays 4 s longer, bright (patch 1326).

The boot logo covers the panel until the wallpaper is there (patches 1319, 1321), but iOS's idle timer for
the first lock screen runs from its own display-on: in run va3 the wallpaper came 15.4 s after the logo and
iOS turned the display off about 1.5 s later; in the boots where iOS asks for display-off before the lock
screen (the deferred off of patch 1321) the panel went dark the moment the wallpaper arrived. The user asked
for 4 more seconds of lock screen before that sleep.

Doing only the display-off late was not enough (run va5, the user's eyes): iOS darkens its picture about a
second after the wallpaper, 0.7 s before it asks for display-off, and stops drawing at that request - the
4 s showed a half-dimmed lock screen. So from the end of the logo hold to the first display-off:
- a copy of the last bright frame is kept in the logo's buffer (taken at most 4 times a second, only when
  the picture's brightness changed); the brightness is the sum of 288 grid points;
- a frame more than 1/16 darker than the brightest one seen is not scanned: VIG0 scans the copy. If no
  display-off follows within 2 s (an alert, the lock screen's own shading), the darker picture is shown
  and is the new measure;
- the backlight does not go under the highest level iOS set since boot (with sweetbl=1 CoreBrightness
  dims it before the sleep; the same during the logo hold);
- the first display-off iOS asks for (or one deferred during the hold) is done lv_bootlogo_lock ms late.
It ends, and iOS's own frame and level are back at once, with a touch or a key, a display-on, or 60 s
without a sleep. Once per boot.

boot-args: lv_bootlogo_lock=MS (default 4000; 0 = the off at once, as before).

usage: python mk_logolock.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''static thread_call_t lv_logo_call;
static const uint8_t *lv_shown_va;''', '''static thread_call_t lv_logo_call;
/* lavender (mk_logolock.py): the first lock screen after the logo */
static int lv_lock_ms = 4000;           /* lv_bootlogo_lock */
static thread_call_t lv_lock_call;      /* does the late display-off */
static volatile UInt32 lv_lock_watch;   /* 1: from the end of the hold to the first display-off */
static bool lv_lock_done;               /* once per boot */
static bool lv_lock_have;               /* the logo's buffer holds a bright lock-screen frame */
static bool lv_lock_want;               /* a bright frame is on the panel: a copy of it at the next tick */
static bool lv_lock_over;               /* VIG0 scans the copy instead of iOS's darker frame */
static uint32_t lv_lock_best, lv_lock_capl, lv_lock_last, lv_lock_said;        /* brightness: the highest, the copy's, the last frame's, logged */
static uint32_t lv_lock_lines;
static uint64_t lv_lock_t0, lv_lock_window, lv_lock_capt, lv_lock_dimt;
static uint64_t lv_lock_pa;             /* iOS's frame under the copy */
static uint32_t lv_lock_stride;
static bool lv_lock_scale;
static uint32_t lv_bl_floor;            /* the backlight stays at or above it during the logo and that lock screen */
extern "C" uint64_t sweet_hid_last_input(void);        /* SweetHID.cpp */
static const uint8_t *lv_shown_va;''')
rep('''		PE_parse_boot_argn("lv_bootlogo_off", &lv_logo_offkeep, sizeof(lv_logo_offkeep));
''', '''		PE_parse_boot_argn("lv_bootlogo_off", &lv_logo_offkeep, sizeof(lv_logo_offkeep));
		PE_parse_boot_argn("lv_bootlogo_lock", &lv_lock_ms, sizeof(lv_lock_ms));
''')

# after the hold: a deferred off waits lv_bootlogo_lock ms; the buffer stays while the lock screen is watched
rep('''	AppleCLCD *fb = (AppleCLCD *)p0;
	if (OSCompareAndSwap(1, 0, &lv_logo_offwait)) {
		lv_logo_offnow(fb);
	}
	IOSleep(100);                           /* VIG0 has left the logo buffer */
	if (fb->fScanPhys != lv_logo_phys && lv_logo_buf != NULL) {''', '''	AppleCLCD *fb = (AppleCLCD *)p0;
	if (lv_lock_watch == 1) {
		/* lavender (mk_logolock.py): the lock screen first; a deferred off lv_bootlogo_lock ms later */
		if (lv_logo_offwait) {
			uint64_t wait = 0;
			nanoseconds_to_absolutetime((uint64_t)lv_lock_ms * 1000000ull, &wait);
			thread_call_enter_delayed(lv_lock_call, mach_absolute_time() + wait);
			IOLog("LV LOGO +%u ms: the deferred display off waits %d ms more (the lock screen)\\n", lv_logo_since(), lv_lock_ms);
		}
		return;                         /* the buffer keeps the bright frame */
	}
	if (OSCompareAndSwap(1, 0, &lv_logo_offwait)) {
		lv_logo_offnow(fb);
	}
	IOSleep(100);                           /* VIG0 has left the logo buffer */
	if (fb->fScanPhys != lv_logo_phys && lv_logo_buf != NULL) {''')

rep('''/* the hold ends: iOS's frame (if VIG0 scans the logo) back, then lv_logo_work */
static void
lv_logo_end(AppleCLCD *fb)
{
	lv_logo_state = 2;''', '''/* lavender (mk_logolock.py): how bright a frame is: r+g+b over 12x24 grid points */
static uint32_t
lv_lum(const uint8_t *va, uint32_t stride, uint32_t w, uint32_t h)
{
	uint32_t sum = 0;
	for (uint32_t gy = 0; gy < 24; gy++) {
		for (uint32_t gx = 0; gx < 12; gx++) {
			uint32_t x = (2 * gx + 1) * w / 24, y = (2 * gy + 1) * h / 48;
			const volatile uint8_t *p = (const volatile uint8_t *)(va + (uint64_t)y * stride + (uint64_t)x * 4);
			sum += (uint32_t)p[0] + p[1] + p[2];
		}
	}
	return sum;
}

/* VIG0 back from the bright copy to iOS's frame */
static void
lv_lock_uncover(AppleCLCD *fb)
{
	if (lv_lock_over) {
		lv_lock_over = false;
		if (lv_lock_pa != 0) {
			fb->fScaleWant = lv_lock_scale;
			fb->scanFrom(lv_lock_pa, lv_lock_stride);
		}
	}
}

/* the first lock screen is over: iOS's own frame and backlight level back, the buffer freed (lv_logo_work) */
static void
lv_lock_end(AppleCLCD *fb, const char *why, bool off)
{
	if (!OSCompareAndSwap(1, 0, &lv_lock_watch)) {
		return;
	}
	lv_lock_uncover(fb);
	lv_bl_floor = 0;
	if (!off && fb->fBlCall != NULL) {
		thread_call_enter(fb->fBlCall);         /* the level iOS wants now */
	}
	IOLog("LV LOGO +%u ms: the first lock screen is over (%s)\\n", lv_logo_since(), why);
	thread_call_enter(lv_logo_call);
}

/* after a presented frame while that lock screen is up: a darker one stays under the bright copy */
static void
lv_lock_frame(AppleCLCD *fb)
{
	if (lv_lock_watch != 1 || lv_shown_va == NULL) {
		return;
	}
	uint32_t l = lv_lum(lv_shown_va, lv_shown_stride, fb->fWidth, fb->fHeight);
	uint32_t d = l > lv_lock_said ? l - lv_lock_said : lv_lock_said - l;
	lv_lock_last = l;
	if (l > lv_lock_best) {
		lv_lock_best = l;
	}
	if ((uint64_t)d * 32 > lv_lock_best && lv_lock_lines < 40) {
		lv_lock_lines++;
		lv_lock_said = l;
		IOLog("LV LOGO +%u ms: the lock screen's brightness %u (the highest %u)\\n", lv_logo_since(), l, lv_lock_best);
	}
	if ((uint64_t)l * 16 >= (uint64_t)lv_lock_best * 15) {
		d = l > lv_lock_capl ? l - lv_lock_capl : lv_lock_capl - l;
		lv_lock_over = false;           /* present() has just scanned this frame */
		if ((uint64_t)l * 64 >= (uint64_t)lv_lock_best * 63 && (!lv_lock_have || (uint64_t)d * 200 > lv_lock_best)) {
			lv_lock_capl = l;
			lv_lock_want = true;
		}
		return;
	}
	lv_lock_want = false;
	if (!lv_lock_have) {
		return;
	}
	if (!lv_lock_over) {
		lv_lock_dimt = mach_absolute_time();
		IOLog("LV LOGO +%u ms: iOS darkens the lock screen (%u of %u), the bright frame stays\\n", lv_logo_since(), l,
		    lv_lock_best);
	}
	lv_lock_pa = fb->fScanPhys;
	lv_lock_stride = fb->fScanStride;
	lv_lock_scale = fb->fScaleOn;
	fb->fScaleWant = false;
	fb->scanFrom(lv_logo_phys, fb->fRowBytes);
	lv_lock_over = true;
}

/* every vsync while that lock screen is up (no lock held): its ends, and the copy of a bright frame */
static void
lv_lock_tick(AppleCLCD *fb)
{
	if (lv_lock_watch != 1) {
		return;
	}
	uint64_t now = mach_absolute_time(), t = 0;
	if (lv_logo_offwait) {
		return;                         /* the late display-off is on its way (lv_lock_work) */
	}
	if (sweet_hid_last_input() > lv_lock_t0) {
		lv_lock_end(fb, "a touch or a key", false);
		return;
	}
	if (now > lv_lock_window) {
		lv_lock_end(fb, "no sleep in time", false);
		return;
	}
	nanoseconds_to_absolutetime(2000000000ull, &t);
	if (lv_lock_over && now > lv_lock_dimt + t) {
		/* darker for 2 s and no display-off: not the sleep. This picture is the lock screen now */
		lv_lock_uncover(fb);
		lv_lock_best = lv_lock_last;
		lv_lock_have = false;
		lv_lock_want = true;
		IOLog("LV LOGO +%u ms: no display off after the darker frame, it is shown (%u)\\n", lv_logo_since(), lv_lock_last);
		return;
	}
	if (lv_lock_want && !lv_lock_over && now >= lv_lock_capt && lv_logo_buf != NULL) {
		lv_lock_want = false;
		if (lv_logo_capture(fb)) {
			lv_lock_have = true;
		}
		nanoseconds_to_absolutetime(250000000ull, &t);
		lv_lock_capt = mach_absolute_time() + t;
	}
}

/* the late display-off, unless a display-on dropped it */
static void
lv_lock_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	bool off = OSCompareAndSwap(1, 0, &lv_logo_offwait);
	lv_lock_end(fb, off ? "the late display off" : "display on again", off);
	if (off) {
		lv_logo_offnow(fb);
	}
}

/* the hold ends: iOS's frame (if VIG0 scans the logo) back, then lv_logo_work */
static void
lv_logo_end(AppleCLCD *fb)
{
	if (lv_logo_state == 1 && lv_lock_ms > 0 && lv_lock_call != NULL && !lv_lock_done && lv_logo_buf != NULL) {
		/* lavender (mk_logolock.py): the first lock screen starts */
		uint64_t t = 0;
		lv_lock_done = true;
		lv_lock_have = lv_lock_over = false;
		lv_lock_best = lv_lock_capl = lv_lock_last = lv_lock_said = 0;
		lv_lock_t0 = mach_absolute_time();
		nanoseconds_to_absolutetime(60000000000ull, &t);
		lv_lock_window = lv_lock_t0 + t;
		nanoseconds_to_absolutetime(100000000ull, &t);
		lv_lock_capt = lv_lock_t0 + t;  /* VIG0 has left the logo's buffer by then */
		lv_lock_want = true;
		lv_lock_watch = 1;
	}
	lv_logo_state = 2;''')

rep('''				lv_logo_call = thread_call_allocate(lv_logo_work, fFB);
''', '''				lv_logo_call = thread_call_allocate(lv_logo_work, fFB);
				lv_lock_call = thread_call_allocate(lv_lock_work, fFB);        /* mk_logolock.py */
''')

# the frame path: the brightness of every frame of that lock screen
rep('''	if (lv_shown_va == NULL || !(armed || lv_logo_state == 1 || (lv_wakegrid && lv_wakelog_left > 0))) {
		return;
	}''', '''	if (lv_shown_va == NULL || !(armed || lv_logo_state == 1 || lv_lock_watch == 1 || (lv_wakegrid && lv_wakelog_left > 0))) {
		return;
	}''')
rep('''	if (lv_logo_state != 1) {
		return;
	}
	if (lit >= 6) {
		lv_logo_over = false;           /* this frame is on the panel now */
		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
		lv_logo_end(fb);
		return;
	}''', '''	if (lv_logo_state != 1) {
		lv_lock_frame(fb);              /* lavender: mk_logolock.py */
		return;
	}
	if (lit >= 6) {
		lv_logo_over = false;           /* this frame is on the panel now */
		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
		lv_logo_end(fb);
		lv_lock_frame(fb);              /* lavender (mk_logolock.py): its brightness is the first one */
		return;
	}''')

# the vsync timer, after its lock is dropped
rep('''	IOLockUnlock(fb->fLock);
	sweet_hold_set(retire, false);''', '''	IOLockUnlock(fb->fLock);
	lv_lock_tick(fb);                       /* lavender: mk_logolock.py */
	sweet_hold_set(retire, false);''')

# display off / on while that lock screen is up
rep('''				IOLog("LV LOGO +%u ms: display off during the hold, it ends\\n", lv_logo_since());
				lv_logo_end(fFB);''', '''				IOLog("LV LOGO +%u ms: display off during the hold, it ends\\n", lv_logo_since());
				if (lv_lock_ms > 0 && lv_lock_call != NULL && !lv_lock_done && lv_logo_buf != NULL) {
					/* lavender (mk_logolock.py): iOS's frame first, the off lv_bootlogo_lock ms later (lv_logo_work) */
					(void)OSCompareAndSwap(0, 1, &lv_logo_offwait);
					lv_logo_end(fFB);
					break;
				}
				lv_logo_end(fFB);''')
rep('''			} else if (!off && OSCompareAndSwap(1, 0, &lv_logo_offwait)) {
				IOLog("LV LOGO +%u ms: display on again, the deferred off is dropped\\n", lv_logo_since());
			}''', '''			} else if (!off && OSCompareAndSwap(1, 0, &lv_logo_offwait)) {
				IOLog("LV LOGO +%u ms: display on again, the deferred off is dropped\\n", lv_logo_since());
				if (lv_logo_state == 2) {
					lv_lock_end(fFB, "display on again", false);    /* lavender: mk_logolock.py */
				}
			} else if (off && lv_lock_watch == 1 && !fFB->fPowerOff) {
				/* lavender (mk_logolock.py): the first sleep after the logo: the lock screen stays a little */
				if (lv_logo_offwait) {
					break;                  /* the late off is pending already */
				}
				if (sweet_hid_last_input() > lv_lock_t0) {
					lv_lock_end(fFB, "a touch or a key", true);     /* the user's own sleep: at once */
				} else if (OSCompareAndSwap(0, 1, &lv_logo_offwait)) {
					uint64_t wait = 0;
					nanoseconds_to_absolutetime((uint64_t)lv_lock_ms * 1000000ull, &wait);
					thread_call_enter_delayed(lv_lock_call, mach_absolute_time() + wait);
					IOLog("LV LOGO +%u ms: display off asked, the lock screen stays %d ms more\\n", lv_logo_since(),
					    lv_lock_ms);
					break;
				}
			}''')

# the backlight: not under the highest level since boot during the logo and that lock screen
rep('''	bool ramp = lv_ramp_state != 0;         /* lavender: mk_wakeramp.py */
	IOLockUnlock(fb->fLock);
	if (!off && !ramp && level != fb->fBlSent) {''', '''	bool ramp = lv_ramp_state != 0;         /* lavender: mk_wakeramp.py */
	if (lv_logo_ms != 0 && (lv_logo_state != 2 || lv_lock_watch == 1)) {
		if (level > lv_bl_floor) {
			lv_bl_floor = level;            /* lavender: mk_logolock.py */
		} else if (lv_logo_state == 1 || lv_lock_watch == 1) {
			level = lv_bl_floor;
		}
	}
	IOLockUnlock(fb->fLock);
	if (!off && !ramp && level != fb->fBlSent) {''')
open(path, 'w', newline='\n').write(s)

# SweetHID.cpp: when the last touch report or key event came
path = f'{tree}/iokit/Kernel/arm/hid/SweetHID.cpp'
s = open(path, newline='').read()
rep('''extern "C" void lv_cpu_touch(void);              /* LavenderMetrics.cpp (mk_cpudvfs.py) */
''', '''extern "C" void lv_cpu_touch(void);              /* LavenderMetrics.cpp (mk_cpudvfs.py) */

/* lavender (mk_logolock.py): the mach time of the last touch report or key event */
static volatile uint64_t sweet_input_abs;
extern "C" uint64_t sweet_hid_last_input(void);
uint64_t
sweet_hid_last_input(void)
{
	return sweet_input_abs;
}
''')
rep('''SweetHIDButtons::key(UInt32 usage, bool down)
{
''', '''SweetHIDButtons::key(UInt32 usage, bool down)
{
	sweet_input_abs = mach_absolute_time();         /* lavender: mk_logolock.py */
''')
rep('''	lv_cpu_touch();                                 /* lavender: the Gold clock's touch boost (mk_cpudvfs.py) */
''', '''	lv_cpu_touch();                                 /* lavender: the Gold clock's touch boost (mk_cpudvfs.py) */
	sweet_input_abs = mach_absolute_time();         /* lavender: mk_logolock.py */
''')
open(path, 'w', newline='\n').write(s)
print('mk_logolock: ok')
