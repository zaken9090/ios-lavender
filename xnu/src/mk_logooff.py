"""lavender: the boot logo stays through iOS's display-off before the lock screen (patch 1321).

In about half of the boots (runs lo1, lo7, cp1, rb1) iOS turns the display on early (41-45 s after the first
kernel line), backboardd shows the Apple logo for ~1.5 s, and then iOS turns the display off again while
SpringBoard is still starting. The panel faded the logo out (the "apple dims" the user saw), stayed black
for ~35 s, and the next display-on showed the lock screen without its wallpaper: the hold of patch 1319
ended at that display-off. In the other boots the display-on comes later (52-59 s) and the logo stays.
An iPhone keeps the Apple logo on the panel until the lock screen; now the framebuffer does the same here:
- a display-off while the logo is held and before the first lock-screen frame is deferred: the panel stays
  on and keeps scanning the logo ("SWEET FB: display off deferred (boot logo)"); an all-black frame
  (iOS going dark for that off, run lf1) is held under the logo too but is not taken as the lock screen;
- the next display-on from iOS just clears the deferred off (the panel is on already);
- when the hold ends (the wallpaper, lv_bootlogo or lv_bootlogo_max) and the deferred off is still
  pending, the display goes off then, the same way as a display-off from iOS.
lv_bootlogo_max (patch 1319) is now 60000 by default: in these boots the wallpaper comes ~40 s after the logo.

boot-args:
  lv_bootlogo_off=0   the old way: a display-off during the hold ends it (default 1)

usage: python mk_logooff.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''static int lv_logo_ms = -1, lv_logo_max = 40000, lv_wakegrid;''',
    '''static int lv_logo_ms = -1, lv_logo_max = 60000, lv_wakegrid;
static int lv_logo_offkeep = 1;         /* lavender (mk_logooff.py): lv_bootlogo_off */
static volatile UInt32 lv_logo_offwait; /* 1: iOS asked for display off during the hold, not done yet */
static bool lv_logo_lock;               /* a lock-screen frame came (one with a lit grid point) */''')

# an all-black frame (iOS going dark for the display-off, run lf1: 0 of 9 lit) is not the lock screen: the
# logo stays over it, but the lv_bootlogo timer does not start and a display-off is still deferred
rep('''	if (lv_logo_pa == 0) {
		uint64_t wait = 0, until;       /* the first lock-screen frame: lv_bootlogo ms from now at most */''',
    '''	if (!lv_logo_lock && lit > 0) {
		uint64_t wait = 0, until;       /* the first lock-screen frame: lv_bootlogo ms from now at most */
		lv_logo_lock = true;            /* lavender (mk_logooff.py): an all-black frame is not one */''')

rep('''		PE_parse_boot_argn("lv_bootlogo_max", &lv_logo_max, sizeof(lv_logo_max));''',
    '''		PE_parse_boot_argn("lv_bootlogo_max", &lv_logo_max, sizeof(lv_logo_max));
		PE_parse_boot_argn("lv_bootlogo_off", &lv_logo_offkeep, sizeof(lv_logo_offkeep));''')

rep('''/* after the hold: the buffer freed */
static void
lv_logo_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	IOSleep(100);                           /* VIG0 has left the logo buffer */''',
    '''static void lv_logo_offnow(AppleCLCD *fb);    /* lavender: mk_logooff.py */

/* after the hold: the deferred display-off (mk_logooff.py), the buffer freed */
static void
lv_logo_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	if (OSCompareAndSwap(1, 0, &lv_logo_offwait)) {
		lv_logo_offnow(fb);
	}
	IOSleep(100);                           /* VIG0 has left the logo buffer */''')

# the deferred off itself: what a display-off from iOS does (user client below)
rep('''void
AppleCLCD::present(const uint8_t *rec)
{''', '''/* lavender (mk_logooff.py): the display-off iOS asked for during the boot logo, done now */
static void
lv_logo_offnow(AppleCLCD *fb)
{
	IOLockLock(fb->fLock);
	bool changed = !fb->fPowerOff;
	if (changed) {
		fb->fPowerOff = true;
		fb->fFadeStep = 0;
		fb->fDirty = true;
		lv_ramp_state = 0;
		lv_ramp_frames = 0;
	}
	IOLockUnlock(fb->fLock);
	if (changed && (fb->fDsi != NULL || fb->fWled)) {
		if (lv_ramp_lock != NULL) {
			IOLockLock(lv_ramp_lock);
		}
		fb->setPanelOn(false);
		lavender_ddr_screen(false);
		if (lv_ramp_lock != NULL) {
			IOLockUnlock(lv_ramp_lock);
		}
	}
	IOLog("SWEET FB: display off (deferred for the boot logo, done now)\\n");
}

void
AppleCLCD::present(const uint8_t *rec)
{''')

rep('''			} else if (off && lv_logo_state == 1) {
				IOLog("LV LOGO +%u ms: display off during the hold, it ends\\n", lv_logo_since());
				lv_logo_end(fFB);
			}''', '''			} else if (off && lv_logo_state == 1 && !lv_logo_lock && lv_logo_offkeep) {
				/* lavender (mk_logooff.py): before the lock screen: the logo stays on, the off waits */
				if (OSCompareAndSwap(0, 1, &lv_logo_offwait)) {
					IOLog("LV LOGO +%u ms: display off before the lock screen, the logo stays on until the wallpaper\\n",
					    lv_logo_since());
				}
				IOLog("SWEET FB: display off deferred (boot logo)\\n");
				break;
			} else if (off && lv_logo_state == 1) {
				IOLog("LV LOGO +%u ms: display off during the hold, it ends\\n", lv_logo_since());
				lv_logo_end(fFB);
			} else if (!off && OSCompareAndSwap(1, 0, &lv_logo_offwait)) {
				IOLog("LV LOGO +%u ms: display on again, the deferred off is dropped\\n", lv_logo_since());
			}''')

open(path, 'w', newline='\n').write(s)
print('ok')
