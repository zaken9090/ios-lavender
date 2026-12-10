r"""lavender: the live first lock screen also with the brightness service (patch 1354).

1339 keeps the boot logo until iOS's display-off and "presses" the side button when less than
lv_bootlogo_wake ms of iOS's lit period are left at the first wallpaper frame. It took the start of that
period from the "display on again" after iOS's early off/on pair. With sweetbl=1 (CoreBrightness has its
display) iOS lights the display once and never blanks it early, so the start stayed unknown, the logo went
with the first wallpaper frame and iOS put the display out 0.5-1 s later: logo, a glimpse of the lock
screen, a dark panel until a key (runs sn1210d, sn1210e - the user's "the boot looked laggy").

- Every display-on request during the boot is a start of iOS's period, the first one included.
- An off under the logo after lock-screen frames have begun, with no decision taken yet, is answered like
  the one the logo waited for: not done, the side button once, a whole new period.

usage: python mk_logowake2.py XNU_TREE   (after mk_usbmux.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''			lv_logo_args();                 /* lavender: mk_bootlogo.py */
''', '''			lv_logo_args();                 /* lavender: mk_bootlogo.py */
			if (!off && lv_logo_state != 2 && lv_rewake == 0) {
				lv_rewake_on = mach_absolute_time();    /* lavender (mk_logowake2.py): also the first one */
			}
''')
sub('''			} else if (off && lv_logo_state == 1 && OSCompareAndSwap(1, 2, &lv_rewake)) {
''', '''			} else if (off && lv_logo_state == 1 && lv_rewake_call != NULL &&
			    (OSCompareAndSwap(1, 2, &lv_rewake) || (lv_logo_lock && lv_rewake_ms > 0 && OSCompareAndSwap(0, 2, &lv_rewake)))) {
				/* (mk_logowake2.py: or lock-screen frames have begun and iOS's period is over before the wallpaper) */
''')
open(path, 'w', newline='').write(s)
print('mk_logowake2: ok')
