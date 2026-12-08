"""lavender: the backlight fades out before every display-off (patch 1327).

The display came on with a fade (patch 1311: the backlight dark until a new frame, then up in 250 ms) but
went off in one step: setPanelOn(false) switched the WLED off at once (the user: "an abrupt off"). Now every
display-off first takes the backlight down from the level it has to dark in lv_sleepramp_ms (lv_ramp_step_ms steps,
the mirror of the fade-in's curve: fast at the bright end, slow at the dark one), then the panel goes off
as before. Nothing happens when the level is dark already (with sweetbl=1 CoreBrightness has faded it
before iOS asks for display-off).

- A fade-in still running stops at once.
- No level from iOS reaches the WLED during the fade and until the panel is off.
- The late display-off of the first lock screen (patch 1326) fades over the bright frame; a display-on
  during that fade stops it and the level iOS wants is back.

Both fades now take steps of lv_ramp_step_ms (default 10: 30 steps out, 25 in; they were 16 ms and, with the
~5 ms a WLED level takes to send, 21 ms apart) and keep to their whole time: a step waits for its own
moment, not a fixed nap after the send.

boot-args: lv_sleepramp_ms=MS (default 300; 0 = off in one step, as before);
           lv_ramp_step_ms=MS (default 10, at least 2): the step of the fade-out and of the fade-in
           (lv_wakeramp_ms, patch 1311);
           lv_wledlog_ms=MS (default 250): the shortest gap between "LV WLED" lines (0 = every level); the
           lines now carry the time since boot, to read fades from the log.

usage: python mk_sleepramp.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


# the first lock screen's late off: the fade over the bright frame, a display-on stops it
rep('''/* the late display-off, unless a display-on dropped it */
static void
lv_lock_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
''', '''static bool lv_sleep_ramp(AppleCLCD *fb, volatile UInt32 *still);     /* lavender: mk_sleepramp.py */

/* the late display-off, unless a display-on dropped it */
static void
lv_lock_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	(void)lv_sleep_ramp(fb, &lv_logo_offwait);      /* lavender (mk_sleepramp.py): over the bright frame */
''')

rep('''/* a new frame since display on (force: none came in time): the fade starts */''',
    '''/* lavender (mk_sleepramp.py): the backlight down to dark before a display-off */
static int lv_sleepramp_ms = -1;
static uint64_t lv_sleep_hold;          /* until then no level from iOS goes to the panel (blWork) */

/* false: *still went 0 on the way (a display-on dropped that display-off), the level iOS wants is back */
static bool
lv_sleep_ramp(AppleCLCD *fb, volatile UInt32 *still)
{
	if (lv_sleepramp_ms < 0) {
		lv_sleepramp_ms = 300;
		PE_parse_boot_argn("lv_sleepramp_ms", &lv_sleepramp_ms, sizeof(lv_sleepramp_ms));
	}
	if (lv_sleepramp_ms <= 0 || (fb->fDsi == NULL && !fb->fWled)) {
		return true;
	}
	if (lv_ramp_lock != NULL) {
		IOLockLock(lv_ramp_lock);
	}
	IOLockLock(fb->fLock);
	bool on = !fb->fPowerOff;
	uint32_t from = fb->fBlSent;
	if (from > 0x7ff) {
		from = fb->fBlLevel;            /* no level sent yet: the panel has the bootloader's */
	}
	if (on) {
		lv_ramp_state = 0;              /* a fade-in stops (lv_ramp_work) */
	}
	IOLockUnlock(fb->fLock);
	bool done = true;
	if (on && from > 8) {
		uint32_t steps = lv_ramp_steps(lv_sleepramp_ms);
		uint64_t hold = 0, t0 = mach_absolute_time();
		nanoseconds_to_absolutetime(((uint64_t)lv_sleepramp_ms + 1000) * 1000000ull, &hold);
		lv_sleep_hold = mach_absolute_time() + hold;
		for (uint32_t i = 1; i <= steps; i++) {
			if (still != NULL && *still == 0) {
				done = false;
				break;
			}
			uint32_t left = steps - i;
			uint32_t level = (uint32_t)((uint64_t)from * left * left / ((uint64_t)steps * steps));
			if (level < 1) {
				level = 1;
			}
			fb->fBlSent = level;
			fb->setPanelLevel(level);
			lv_ramp_nap(t0, i, steps, lv_sleepramp_ms);
		}
		if (!done) {
			lv_sleep_hold = 0;
		}
		IOLog("SWEET FB: backlight faded out from %#x, %u steps%s\\n", from, steps, done ? "" : " (stopped: display on again)");
	}
	if (lv_ramp_lock != NULL) {
		IOLockUnlock(lv_ramp_lock);
	}
	if (!done && fb->fBlCall != NULL) {
		thread_call_enter(fb->fBlCall);
	}
	return done;
}

/* a new frame since display on (force: none came in time): the fade starts */''')

# the step of both fades: lv_ramp_step_ms; the fade-in (mk_wakeramp.py) on it
rep('''static void
lv_ramp_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	uint32_t steps = (uint32_t)lv_wakeramp_ms / 16;
	if (steps < 1) {
		steps = 1;
	}
''', '''/* lavender (mk_sleepramp.py): how many steps a fade of ms takes (lv_ramp_step_ms each) */
static int lv_ramp_step_ms = -1;

static uint32_t
lv_ramp_steps(int ms)
{
	if (lv_ramp_step_ms < 0) {
		lv_ramp_step_ms = 10;
		PE_parse_boot_argn("lv_ramp_step_ms", &lv_ramp_step_ms, sizeof(lv_ramp_step_ms));
		if (lv_ramp_step_ms < 2) {
			lv_ramp_step_ms = 2;
		}
	}
	uint32_t n = (uint32_t)ms / (uint32_t)lv_ramp_step_ms;
	return n < 1 ? 1 : n;
}

/* after step i of steps: wait until its share of ms since t0 has passed (the send itself took some of it) */
static void
lv_ramp_nap(uint64_t t0, uint32_t i, uint32_t steps, int ms)
{
	uint64_t ns = 0, want = (uint64_t)ms * 1000000ull * i / steps;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	if (want > ns + 1000000ull) {
		IOSleep((uint32_t)((want - ns) / 1000000ull));
	}
}

static void
lv_ramp_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	uint32_t steps = lv_ramp_steps(lv_wakeramp_ms);
	uint64_t t0 = mach_absolute_time();
''')
rep('''			IOSleep((uint32_t)lv_wakeramp_ms / steps);
''', '''			lv_ramp_nap(t0, i, steps, lv_wakeramp_ms);
''')

# a deferred display-off (patches 1321, 1326)
rep('''lv_logo_offnow(AppleCLCD *fb)
{
	IOLockLock(fb->fLock);''', '''lv_logo_offnow(AppleCLCD *fb)
{
	(void)lv_sleep_ramp(fb, NULL);          /* lavender: mk_sleepramp.py */
	IOLockLock(fb->fLock);''')

# every display-off from iOS
rep('''			lv_ramp_init(fFB);                      /* lavender: mk_wakeramp.py */
''', '''			lv_ramp_init(fFB);                      /* lavender: mk_wakeramp.py */
			if (off) {
				(void)lv_sleep_ramp(fFB, NULL);         /* lavender: mk_sleepramp.py */
			}
''')

# no level from iOS while the backlight fades out and until the panel is off
rep('''	if (!off && !ramp && level != fb->fBlSent) {''',
    '''	if (!off && !ramp && level != fb->fBlSent && mach_absolute_time() > lv_sleep_hold) {''')

# the WLED log (mk_wledlog.py): the time of every line, and the gap between lines as a boot-arg (fades)
rep('''	if (last_log == 0 || ns >= 250 * NSEC_PER_MSEC || r != 0) {
		last_log = now;
		IOLog("LV WLED: level %#x (panel scale %#x): %d\\n", w, level, r);''', '''	static int gap_ms = -1;
	if (gap_ms < 0) {
		gap_ms = 250;
		PE_parse_boot_argn("lv_wledlog_ms", &gap_ms, sizeof(gap_ms));
	}
	if (last_log == 0 || ns >= (uint64_t)gap_ms * NSEC_PER_MSEC || r != 0) {
		uint64_t t = 0;
		last_log = now;
		absolutetime_to_nanoseconds(now, &t);
		IOLog("LV WLED: t=%u level %#x (panel scale %#x): %d\\n", (uint32_t)(t / NSEC_PER_MSEC), w, level, r);''')

open(path, 'w', newline='\n').write(s)
print('mk_sleepramp: ok')
