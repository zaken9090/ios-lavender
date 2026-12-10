r"""lavender: the backlight reaches iOS's level while the boot logo is still up (patch 1372).

The user (2026-12-10, after patch 1371): "after the logo the blink goes on". The logo stands at the bootloader's
backlight level (raw 0x7ff); iOS's level for the first lock screen is about half of it (123 nits, raw 0x3f3).
1371 made the step at the logo's end a 0.4 s ramp - the lock screen still appeared bright and went darker.

Now the change happens under the logo: once iOS has raised its level after its second display-on (the moment
mk_logosettle.py waits for), a thread takes the backlight from the logo's level to iOS's in a ramp
(lv_logo_blpre ms, default 400, 0 = off; it starts 250 ms after the rise, when iOS's own ramp is over), and the
logo waits for its end (not longer than it waits for iOS's level: lv_logo_blwait) - in the first version the
logo went 0.3 s into the ramp, and the user still saw the lock screen go darker.

usage: python mk_logoblpre.py XNU_TREE   (after mk_logoramp.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''/* lavender (mk_sleepramp.py): the backlight down to dark before a display-off */
static int lv_sleepramp_ms = -1;
static uint64_t lv_sleep_hold;          /* until then no level from iOS goes to the panel (blWork) */
''', '''/* lavender (mk_sleepramp.py): the backlight down to dark before a display-off */
static int lv_sleepramp_ms = -1;
static uint64_t lv_sleep_hold;          /* until then no level from iOS goes to the panel (blWork) */

/* lavender (mk_logoblpre.py): under the boot logo, from its backlight level to the one iOS wants for the lock screen */
static thread_call_t lv_blpre_call;
static int lv_blpre_ms = -1;

static void
lv_blpre_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	uint32_t from, level, steps = (uint32_t)lv_blpre_ms / 25;

	IOLockLock(fb->fLock);
	from = fb->fBlSent;
	level = fb->fBlLevel > lv_bl_floor ? fb->fBlLevel : lv_bl_floor;        /* (what blWork sends at the logo's end) */
	IOLockUnlock(fb->fLock);
	if (lv_logo_state != 1 || fb->fPowerOff || from > 0x7ff || level > 0x7ff || level < 8 || steps == 0 ||
	    (from < level + 40 && level < from + 40)) {
		lv_blpre_busy = false;
		return;
	}
	if (steps > 80) {
		steps = 80;
	}
	IOLog("LV LOGO +%u ms: the backlight goes to iOS's level under the logo, %#x -> %#x''' + chr(92) + '''n", lv_logo_since(), from, level);
	for (uint32_t i = 1; i <= steps; i++) {
		uint32_t now = (uint32_t)((int32_t)from + ((int32_t)level - (int32_t)from) * (int32_t)i / (int32_t)steps);

		if (lv_logo_state != 1 || fb->fPowerOff || mach_absolute_time() <= lv_sleep_hold) {
			break;                          /* the logo ended, or a display-off: theirs from here */
		}
		fb->fBlSent = now;
		fb->setPanelLevel(now);
		IOSleep(25);
	}
	lv_blpre_busy = false;                  /* the logo may go now (lv_logo_ready()) */
}
''')
sub('''		} else if (lv_bl_wait && (uint32_t)level > lv_bl_low + 40) {
			lv_bl_rose = true;      /* iOS lights the backlight for its second period */
		}
''', '''		} else if (lv_bl_wait && (uint32_t)level > lv_bl_low + 40) {
			if (!lv_bl_rose) {              /* lavender (mk_logoblpre.py): the logo's backlight to that level, soon */
				if (lv_blpre_ms < 0) {
					lv_blpre_ms = 400;
					PE_parse_boot_argn("lv_logo_blpre", &lv_blpre_ms, sizeof(lv_blpre_ms));
				}
				if (lv_blpre_call == NULL && lv_blpre_ms > 0) {
					lv_blpre_call = thread_call_allocate(lv_blpre_work, this);
				}
				if (lv_blpre_call != NULL && lv_blpre_ms > 0) {
					uint64_t at = 0;
					clock_interval_to_deadline(250, kMillisecondScale, &at);
					lv_blpre_busy = true;
					thread_call_enter_delayed(lv_blpre_call, at);
				}
			}
			lv_bl_rose = true;      /* iOS lights the backlight for its second period */
		}
''')
# the logo waits for that ramp (not longer than for iOS's level: lv_logo_blwait)
sub('''static uint64_t lv_bl_soft;             /* the logo went without that level: until then a higher one comes in steps */
''', '''static uint64_t lv_bl_soft;             /* the logo went without that level: until then a higher one comes in steps */
static volatile bool lv_blpre_busy;     /* (mk_logoblpre.py) the backlight is on its way to iOS's level under the logo */
''')
sub('''	return !lv_bl_wait || !lv_bl_seen || lv_bl_rose || now > lv_settle_blmax;
''', '''	if (lv_blpre_busy && now <= lv_settle_blmax) {
		return false;                   /* lavender (mk_logoblpre.py): the backlight's ramp under the logo first */
	}
	return !lv_bl_wait || !lv_bl_seen || lv_bl_rose || now > lv_settle_blmax;
''')
open(p, 'w', newline='').write(s)
print('ok')
