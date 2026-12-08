"""lavender: the first lock screen after the boot logo stays 4 s longer (patch 1326).

The boot logo covers the panel until the wallpaper is there (patches 1319, 1321), but iOS's idle timer for
the first lock screen runs from its own display-on: in run va3 the wallpaper came 15.4 s after the logo and
iOS turned the display off about 1.5 s later; in the boots where iOS asks for display-off before the lock
screen (the deferred off of patch 1321) the panel went dark the moment the wallpaper arrived. The user asked
for 4 more seconds of lock screen before that sleep.

Now the first display-off after the logo is done lv_bootlogo_lock ms late (default 4000):
- an off deferred during the hold is done that long after the hold ends, not at once;
- an off iOS asks for within 60 s after the hold is done that long after the request (once per boot).
A display-on in between drops the pending off, as before (a touch or the Power key wakes iOS, which asks
for display-on: the panel is on already).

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
static int lv_lock_ms = 4000;           /* lavender (mk_logolock.py): lv_bootlogo_lock */
static thread_call_t lv_lock_call;      /* does the late display-off */
static uint64_t lv_lock_window;         /* until then a display-off from iOS is done late */
static bool lv_lock_done;               /* once per boot */
static const uint8_t *lv_shown_va;''')
rep('''		PE_parse_boot_argn("lv_bootlogo_off", &lv_logo_offkeep, sizeof(lv_logo_offkeep));
''', '''		PE_parse_boot_argn("lv_bootlogo_off", &lv_logo_offkeep, sizeof(lv_logo_offkeep));
		PE_parse_boot_argn("lv_bootlogo_lock", &lv_lock_ms, sizeof(lv_lock_ms));
''')
rep('''	AppleCLCD *fb = (AppleCLCD *)p0;
	if (OSCompareAndSwap(1, 0, &lv_logo_offwait)) {
		lv_logo_offnow(fb);
	}
	IOSleep(100);                           /* VIG0 has left the logo buffer */''', '''	AppleCLCD *fb = (AppleCLCD *)p0;
	uint64_t win = 0;
	nanoseconds_to_absolutetime(60000000000ull, &win);
	lv_lock_window = mach_absolute_time() + win;
	if (lv_logo_offwait && lv_lock_ms > 0 && lv_lock_call != NULL && !lv_lock_done) {
		/* lavender (mk_logolock.py): the lock screen first, the deferred off lv_bootlogo_lock ms later */
		uint64_t wait = 0;
		lv_lock_done = true;
		nanoseconds_to_absolutetime((uint64_t)lv_lock_ms * 1000000ull, &wait);
		thread_call_enter_delayed(lv_lock_call, mach_absolute_time() + wait);
		IOLog("LV LOGO +%u ms: the deferred display off waits %d ms more (the lock screen)\\n", lv_logo_since(), lv_lock_ms);
	} else if (OSCompareAndSwap(1, 0, &lv_logo_offwait)) {
		lv_logo_offnow(fb);
	}
	IOSleep(100);                           /* VIG0 has left the logo buffer */''')
rep('''/* the hold ends: iOS's frame (if VIG0 scans the logo) back, then lv_logo_work */''',
    '''/* lavender (mk_logolock.py): the late display-off, unless a display-on dropped it */
static void
lv_lock_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	if (OSCompareAndSwap(1, 0, &lv_logo_offwait)) {
		lv_logo_offnow((AppleCLCD *)p0);
	}
}

/* the hold ends: iOS's frame (if VIG0 scans the logo) back, then lv_logo_work */''')
rep('''				lv_logo_call = thread_call_allocate(lv_logo_work, fFB);
''', '''				lv_logo_call = thread_call_allocate(lv_logo_work, fFB);
				lv_lock_call = thread_call_allocate(lv_lock_work, fFB);        /* mk_logolock.py */
''')
rep('''				IOLog("LV LOGO +%u ms: display off during the hold, it ends\\n", lv_logo_since());
				lv_logo_end(fFB);''', '''				IOLog("LV LOGO +%u ms: display off during the hold, it ends\\n", lv_logo_since());
				if (lv_lock_ms > 0 && lv_lock_call != NULL && !lv_lock_done) {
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
			} else if (off && lv_logo_state == 2 && lv_lock_ms > 0 && lv_lock_call != NULL && !lv_lock_done &&
			    !fFB->fPowerOff && mach_absolute_time() < lv_lock_window) {
				/* lavender (mk_logolock.py): the first sleep after the logo: the lock screen stays a little */
				lv_lock_done = true;
				if (OSCompareAndSwap(0, 1, &lv_logo_offwait)) {
					uint64_t wait = 0;
					nanoseconds_to_absolutetime((uint64_t)lv_lock_ms * 1000000ull, &wait);
					thread_call_enter_delayed(lv_lock_call, mach_absolute_time() + wait);
					IOLog("LV LOGO +%u ms: display off asked, the lock screen stays %d ms more\\n", lv_logo_since(),
					    lv_lock_ms);
				}
				break;
			}''')
open(path, 'w', newline='\n').write(s)
print('mk_logolock: ok')
