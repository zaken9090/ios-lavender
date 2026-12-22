"""lavender: "charging" reaches iOS when the first lock screen is near (patch 1576).

The user's report: two bolts on the battery icon of the first lock screen after the boot logo. The second one is the
"Large_Bolt" view of the iPhone X charging animation of the status bar: battery state 0 -> 1 on a live status bar starts an
expansion (0.3 s), a hold (3 s) and a collapse (0.3 s), each animation with a watchdog of 0.6 s. SpringBoard gets its first
battery state right after its start-up, when its main thread is busiest; here that takes longer than on an iPhone, the watchdog
ends the animation early ("Status bar animation took longer than expected and was ended early"), the view is kept and made
opaque, and it stays until the next update of the status bar (7 of 11 boots; with lv_bootlogo_wake=0 the two bolts are there
from the lock screen's first frame, 3 of 3).

A change from "on external power, not charging" (state 2) to "charging" (1) does not start that animation. So the driver
tells iOS "charging" only when the boot logo is about to go: at iOS's display on under the logo, or when the lock screen is
shown; until then it says "on external power, not charging", as a charger does in its first seconds. The change itself is an
update of the status bar. Without those events (no logo) the hold ends lv_batt_boot seconds after the driver's start.

Boot-arg: lv_batt_boot=N (120): the longest hold, seconds; 0: "charging" from the first reading, as before. (The first lock
screen comes 45-60 s after the driver's start: a limit of 40 s ended the hold before SpringBoard was there, 2 of 4 boots
had the two bolts again.)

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
 * lavender (mk_battboot.py): "charging" waits for the first lock screen (the status bar's charging animation, started by
 * the first battery state SpringBoard gets, is cut by its watchdog at start-up and leaves a second bolt).
 * 1 held, 0 told; sweet_battery_boot_release: the logo is about to go (SweetFramebuffer.cpp).
 */
static volatile UInt32 lv_batt_boot = 2;        /* 2: the boot-arg not read yet */
static uint64_t lv_batt_boot_t0;
static uint32_t lv_batt_boot_s = 120;           /* the longest hold, s (lv_batt_boot) */
static uint32_t lv_batt_boot_ms = 2000;         /* "charging" this long after the lock screen is shown (lv_batt_boot_ms) */
static volatile UInt32 lv_batt_boot_asked;
static uint64_t lv_batt_boot_at;                /* when to tell; 0 not known yet */
static IOTimerEventSource *lv_batt_timer;

extern "C" void
sweet_battery_boot_release(void)
{
	if (lv_batt_boot == 1 && OSCompareAndSwap(0, 1, &lv_batt_boot_asked)) {
		uint64_t d = 0;
		nanoseconds_to_absolutetime((uint64_t)lv_batt_boot_ms * 1000000ull, &d);
		lv_batt_boot_at = mach_absolute_time() + d;
		IOLog("SWEET BATTERY: the first lock screen is shown: iOS is told the charging state in %u ms\\n", lv_batt_boot_ms);
		if (lv_batt_timer != NULL) {
			lv_batt_timer->setTimeoutMS(lv_batt_boot_ms + 1);       /* a reading then, on the work loop */
		}
	}
}

void
SweetBattery::publish(unsigned percent, unsigned mv, int ma, bool external,
    bool capable, bool charging, bool full, bool measured, bool currentValid)
{
	if (lv_batt_boot == 2) {
		(void)PE_parse_boot_argn("lv_batt_boot", &lv_batt_boot_s, sizeof(lv_batt_boot_s));
		(void)PE_parse_boot_argn("lv_batt_boot_ms", &lv_batt_boot_ms, sizeof(lv_batt_boot_ms));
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
		} else {
			charging = false;
		}
	}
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
extern "C" void sweet_battery_boot_release(void);      /* SweetBattery.cpp (mk_battboot.py) */
'''),
    ('''		IOLog("LV LOGO +%u ms: the lock screen shown\\n", lv_logo_since());
''', '''		IOLog("LV LOGO +%u ms: the lock screen shown\\n", lv_logo_since());
		sweet_battery_boot_release();           /* lavender (mk_battboot.py) */
'''),
    ('''		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_logo_since());
''', '''		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_logo_since());
		sweet_battery_boot_release();           /* lavender (mk_battboot.py) */
'''),
    ('''		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
''', '''		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
		sweet_battery_boot_release();           /* lavender (mk_battboot.py) */
'''),
])
