"""lavender: "charging" reaches iOS when the first lock screen is shown (patch 1576).

The user's report: two bolts on the battery icon of the first lock screen after the boot logo, and often no cellular item on
the home screen. The second bolt is the "Large_Bolt" view of the iPhone X charging animation of the status bar: battery state
0 -> 1 on a live status bar starts an expansion (0.3 s), a hold (3 s) and a collapse (0.3 s), each animation with a watchdog
of 0.6 s, and the other items of that corner are hidden meanwhile. SpringBoard's status bar starts at "no battery state" and
gets the real one a moment later, on its busiest seconds; here they are longer than an iPhone's, the watchdog ends the
animation early, the view is kept and made opaque, and the hidden items may stay hidden (7 of 11 boots).

A change from "on external power, not charging" (state 2) to "charging" (1) does not start that animation, nor does 0 -> 2.
powerd's "Is Charging" is our IsCharging, but BatteryCenter also takes "Show Charging UI", which is AppleRawExternalConnected,
as charging (a hold of IsCharging alone changed nothing: 8 of 16 boots with two bolts). So from its start until the first
lock screen is shown the driver says: external power connected, raw external not yet, not charging - as a charger's first
moments; then the measured state. The bolt comes with the lock screen, no animation, nothing else fires (chime, wake and the
lock screen's charging view go by ExternalConnected, which stays true).

Not held when the battery is at 25 % or less: SpringBoard's Low Battery alert goes by IsCharging.

Boot-args: lv_batt_boot=N (120): the longest hold, seconds from the driver's start; 0: no hold, as before.
lv_batt_boot_ms=N (0): the state is told N ms after the event. lv_batt_boot_early=0: the event is the lock screen shown
only; default 1: also iOS's display on under the logo (the re-wake of 1339, a second or two before the lock screen is shown),
so that the lock screen comes with its bolt (told at the lock screen, the icon's change from white to green was on its first
frames).

usage: python mk_battboot.py XNU_TREE   (after mk_isppll.py)
"""
import sys

tree = sys.argv[1]


def patch(path, subs):
    s = open(path, newline='').read()
    for a, b in subs:
        assert s.count(a) == 1, (path, s.count(a), a[:80])
        s = s.replace(a, b)
    open(path, 'w', newline='').write(s)


patch(tree + '/iokit/Kernel/arm/SweetBattery.cpp', [
    ('''void
SweetBattery::publish(unsigned percent, unsigned mv, int ma, bool external,
    bool capable, bool charging, bool full, bool measured, bool currentValid)
{
''', '''/*
 * lavender (mk_battboot.py): "charging" and the raw external flag wait for the first lock screen (the status bar's charging
 * animation, started by a first battery state "charging", is cut by its watchdog at SpringBoard's start and leaves a second
 * bolt). 1 held, 0 told; sweet_battery_boot_release: the lock screen is shown (SweetFramebuffer.cpp).
 */
static volatile UInt32 lv_batt_boot = 2;        /* 2: the boot-arg not read yet */
static uint64_t lv_batt_boot_t0;
static uint32_t lv_batt_boot_s = 120;           /* the longest hold, s (lv_batt_boot) */
static uint32_t lv_batt_boot_ms = 0;            /* "charging" this long after the lock screen is shown (lv_batt_boot_ms) */
static uint32_t lv_batt_boot_early = 1;         /* told at iOS's display on under the logo already (lv_batt_boot_early) */
static volatile UInt32 lv_batt_boot_asked;
static uint64_t lv_batt_boot_at;                /* when to tell; 0 not known yet */
static IOTimerEventSource *lv_batt_timer;

extern "C" void
sweet_battery_boot_release(int early)
{
	if (early && !lv_batt_boot_early) {
		return;
	}
	if (lv_batt_boot == 1 && OSCompareAndSwap(0, 1, &lv_batt_boot_asked)) {
		uint64_t d = 0;
		nanoseconds_to_absolutetime((uint64_t)lv_batt_boot_ms * 1000000ull, &d);
		lv_batt_boot_at = mach_absolute_time() + d;
		IOLog("SWEET BATTERY: the first lock screen %s: iOS is told the charging state in %u ms\\n", early ? "comes" : "is shown",
		    lv_batt_boot_ms);
		if (lv_batt_timer != NULL) {
			lv_batt_timer->setTimeoutMS(lv_batt_boot_ms + 1);       /* a reading then, on the work loop */
		}
	}
}

void
SweetBattery::publish(unsigned percent, unsigned mv, int ma, bool external,
    bool capable, bool charging, bool full, bool measured, bool currentValid)
{
	bool lv_batt_held = false;
	if (lv_batt_boot == 2) {
		(void)PE_parse_boot_argn("lv_batt_boot", &lv_batt_boot_s, sizeof(lv_batt_boot_s));
		(void)PE_parse_boot_argn("lv_batt_boot_ms", &lv_batt_boot_ms, sizeof(lv_batt_boot_ms));
		(void)PE_parse_boot_argn("lv_batt_boot_early", &lv_batt_boot_early, sizeof(lv_batt_boot_early));
		lv_batt_boot_t0 = mach_absolute_time();
		lv_batt_boot = lv_batt_boot_s != 0 ? 1 : 0;
	}
	if (lv_batt_boot == 1) {
		const uint64_t now = mach_absolute_time();
		uint64_t ns = 0;
		absolutetime_to_nanoseconds(now - lv_batt_boot_t0, &ns);
		if (lv_batt_boot_at != 0 && now >= lv_batt_boot_at) {
			(void)OSCompareAndSwap(1, 0, &lv_batt_boot);
		} else if (ns > (uint64_t)lv_batt_boot_s * 1000000000ull) {
			if (OSCompareAndSwap(1, 0, &lv_batt_boot)) {    /* no logo told us: not for ever */
				IOLog("SWEET BATTERY: no first lock screen in %u s: iOS is told the charging state now\\n",
				    lv_batt_boot_s);
			}
		} else if (!external || percent <= 25) {
			(void)OSCompareAndSwap(1, 0, &lv_batt_boot);    /* nothing to hold, or the Low Battery alert's range */
		} else {
			charging = false;
			lv_batt_held = true;
		}
	}
'''),
    ('''	putBool("AppleRawExternalConnected", external);
''', '''	putBool("AppleRawExternalConnected", external && !lv_batt_held);       /* lavender (mk_battboot.py): "Show Charging UI" */
'''),
    ('''			fTimerAdded = true;
			fRunning = true;
			fTimer->setTimeoutMS(10000);
''', '''			fTimerAdded = true;
			fRunning = true;
			lv_batt_timer = fTimer;                 /* lavender (mk_battboot.py) */
			fTimer->setTimeoutMS(10000);
'''),
    ('''	self->fRunning = false;
	self->fTimer->cancelTimeout();
''', '''	self->fRunning = false;
	lv_batt_timer = NULL;                           /* lavender (mk_battboot.py) */
	self->fTimer->cancelTimeout();
'''),
])

patch(tree + '/iokit/Kernel/arm/SweetFramebuffer.cpp', [
    ('''extern "C" void sweet_hid_key(int key, int down);      /* SweetHID.cpp */
''', '''extern "C" void sweet_hid_key(int key, int down);      /* SweetHID.cpp */
extern "C" void sweet_battery_boot_release(int early);  /* SweetBattery.cpp (mk_battboot.py) */
'''),
    ('''		IOLog("LV LOGO +%u ms: the lock screen shown\\n", lv_logo_since());
''', '''		IOLog("LV LOGO +%u ms: the lock screen shown\\n", lv_logo_since());
		sweet_battery_boot_release(0);          /* lavender (mk_battboot.py) */
'''),
    ('''		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_logo_since());
''', '''		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_logo_since());
		sweet_battery_boot_release(0);          /* lavender (mk_battboot.py) */
'''),
    ('''		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
''', '''		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
		sweet_battery_boot_release(0);          /* lavender (mk_battboot.py) */
'''),
    ('''				IOLog("LV LOGO +%u ms: display on again, the deferred off is dropped\\n", lv_logo_since());
''', '''				IOLog("LV LOGO +%u ms: display on again, the deferred off is dropped\\n", lv_logo_since());
				sweet_battery_boot_release(1);          /* lavender (mk_battboot.py) the lock screen comes in a second or two */
'''),
])
