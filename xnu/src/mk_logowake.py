"""lavender: the first lock screen after the boot logo is a live one (patch 1339).

iOS lights the display about 6 s before the lock screen's wallpaper is ready and puts it out a fixed
7.0-8.0 s after lighting it; touches on the lock screen do not move that (runs lk2-lk5: taps, a swipe).
The boot logo covers those 6 s, so the lock screen was seen for ~1.3-2.5 s. 1326 then kept a copy of the
last bright frame for 4 s: a still picture, the status bar (Wi-Fi, cellular) frozen in it - the user's report.

Now, if less than lv_bootlogo_wake ms (default 4000) of iOS's period are left when the wallpaper arrives,
the logo stays until iOS asks for the display off; that off is not done, the side button is "pressed" once
(SweetHID), iOS lights the display again and the logo goes with the first wallpaper frame after that: the
lock screen is live for iOS's whole period, then sleeps with the usual fade. lv_bootlogo_wake=0: as before
1326 (the lock screen for what is left). lv_bootlogo_lock (1326's still frame) is 0 by default now; its code
goes when the patches are regenerated.

Also: a lock-screen frame drawn while iOS had the display off (3 of 8 boots: a frame at +1.4..2.1 s) started
the lv_bootlogo limit, the logo ended at +7.5 s before iOS lit the display (+8.4..10 s) and the lock screen
came up without its wallpaper; the limit now starts again when iOS lights the display.

Boot-args: lv_bootlogo_wake (ms, default 4000), lv_bootlogo_period (ms, default 7500: iOS's lit period,
only for the decision above).

usage: python mk_logowake.py XNU_TREE   (after mk_wlanceidle.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int lv_lock_ms = 4000;           /* lv_bootlogo_lock */
''', '''static int lv_lock_ms = 0;              /* lv_bootlogo_lock (mk_logowake.py: off, a still picture) */
/* lavender (mk_logowake.py): the lock screen starts a full period of iOS's */
static int lv_rewake_ms = 4000;         /* lv_bootlogo_wake: at least this much of the lock screen */
static int lv_rewake_period = 7500;     /* lv_bootlogo_period: iOS puts the display out this long after lighting it */
static volatile UInt32 lv_rewake;       /* 0 not yet, 1 the wallpaper is there: waiting for iOS's off, 2 the button pressed, 3 over */
static uint64_t lv_rewake_on;           /* when iOS lit the display last */
static thread_call_t lv_rewake_call;
extern "C" void sweet_hid_key(int key, int down);      /* SweetHID.cpp */
''')

sub('''		PE_parse_boot_argn("lv_bootlogo_lock", &lv_lock_ms, sizeof(lv_lock_ms));
''', '''		PE_parse_boot_argn("lv_bootlogo_lock", &lv_lock_ms, sizeof(lv_lock_ms));
		PE_parse_boot_argn("lv_bootlogo_wake", &lv_rewake_ms, sizeof(lv_rewake_ms));
		PE_parse_boot_argn("lv_bootlogo_period", &lv_rewake_period, sizeof(lv_rewake_period));
''')

sub('''/* the hold ends: iOS's frame (if VIG0 scans the logo) back, then lv_logo_work */
static void
lv_logo_end(AppleCLCD *fb)
{
''', '''/* lavender (mk_logowake.py): the side button, once: iOS lights the display again */
static void
lv_rewake_work(__unused thread_call_param_t p0, __unused thread_call_param_t p1)
{
	sweet_hid_key(0, 1);
	IOSleep(60);
	sweet_hid_key(0, 0);
}

/*
 * lavender (mk_logowake.py): a wallpaper frame during the hold. true: the logo stays (iOS's period is nearly
 * over; its display-off comes first, then the button and a whole new period).
 */
static bool
lv_rewake_hold(void)
{
	uint64_t now = mach_absolute_time(), ns = 0, t = 0;
	if (lv_rewake == 1 || lv_rewake == 2) {
		return true;
	}
	if (lv_rewake != 0 || lv_rewake_ms <= 0 || lv_rewake_call == NULL || lv_rewake_on == 0 || lv_logo_offwait) {
		return false;
	}
	absolutetime_to_nanoseconds(now - lv_rewake_on, &ns);
	int left = lv_rewake_period - (int)(ns / 1000000);
	if (left >= lv_rewake_ms) {
		lv_rewake = 3;
		IOLog("LV LOGO +%u ms: about %d ms of iOS's period left for the lock screen, enough\\n", lv_logo_since(), left);
		return false;
	}
	lv_rewake = 1;
	nanoseconds_to_absolutetime((uint64_t)((left > 0 ? left : 0) + 3000) * 1000000ull, &t);
	if (now + t > lv_logo_until) {
		lv_logo_until = now + t;
	}
	IOLog("LV LOGO +%u ms: the wallpaper is there, about %d ms of iOS's period left: the logo stays until its display off\\n",
	    lv_logo_since(), left);
	return true;
}

/* the hold ends: iOS's frame (if VIG0 scans the logo) back, then lv_logo_work */
static void
lv_logo_end(AppleCLCD *fb)
{
	if (lv_rewake != 3) {
		lv_rewake = 3;                  /* lavender (mk_logowake.py): the logo is gone, no button any more */
	}
''')

sub('''	if (lit >= 6) {
		lv_logo_over = false;           /* this frame is on the panel now */
		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
''', '''	if (lit >= 6 && !lv_rewake_hold()) {    /* lavender: mk_logowake.py */
		lv_logo_over = false;           /* this frame is on the panel now */
		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
''')

sub('''	if (!lv_logo_over) {
		IOLog("LV LOGO +%u ms: a frame without the wallpaper (%d of 9 lit), the logo stays\\n", lv_logo_since(), lit);
	}
''', '''	if (!lv_logo_over && lit < 6) {
		IOLog("LV LOGO +%u ms: a frame without the wallpaper (%d of 9 lit), the logo stays\\n", lv_logo_since(), lit);
	}
''')

sub('''				lv_lock_call = thread_call_allocate(lv_lock_work, fFB);        /* mk_logolock.py */
''', '''				lv_lock_call = thread_call_allocate(lv_lock_work, fFB);        /* mk_logolock.py */
				lv_rewake_call = thread_call_allocate(lv_rewake_work, fFB);    /* mk_logowake.py */
''')

sub('''			} else if (off && lv_logo_state == 1 && !lv_logo_lock && lv_logo_offkeep) {
''', '''			} else if (off && lv_logo_state == 1 && OSCompareAndSwap(1, 2, &lv_rewake)) {
				/* lavender (mk_logowake.py): the off the logo waited for: not done, the button instead */
				(void)OSCompareAndSwap(0, 1, &lv_logo_offwait);
				IOLog("LV LOGO +%u ms: iOS's display off under the logo: the side button for a new period\\n", lv_logo_since());
				IOLog("SWEET FB: display off deferred (boot logo)\\n");
				thread_call_enter(lv_rewake_call);
				break;
			} else if (off && lv_logo_state == 1 && !lv_logo_lock && lv_logo_offkeep) {
''')

sub('''				IOLog("LV LOGO +%u ms: display on again, the deferred off is dropped\\n", lv_logo_since());
''', '''				IOLog("LV LOGO +%u ms: display on again, the deferred off is dropped\\n", lv_logo_since());
				lv_rewake_on = mach_absolute_time();            /* lavender: mk_logowake.py */
				(void)OSCompareAndSwap(2, 3, &lv_rewake);
				if (lv_logo_state == 1 && lv_logo_lock) {
					/* a frame drawn while iOS had the display off started the lv_bootlogo limit: again from the next one */
					uint64_t w = 0;
					lv_logo_lock = false;
					nanoseconds_to_absolutetime((uint64_t)lv_logo_max * 1000000ull, &w);
					lv_logo_until = lv_logo_t0 + w;
				}
''')

sub('''				lv_wake_t0 = mach_absolute_time();
				lv_wakelog_left = lv_wakelog;
''', '''				lv_wake_t0 = mach_absolute_time();
				if (!off) {
					lv_rewake_on = lv_wake_t0;      /* lavender: mk_logowake.py */
				}
				lv_wakelog_left = lv_wakelog;
''')
open(path, 'w', newline='\n').write(s)
print('mk_logowake: ok')
