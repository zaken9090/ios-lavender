r"""lavender: the backlight does not move under the boot logo (patch 1356).

With sweetbl=1 CoreBrightness starts setting levels ~9 s after the logo appears (its stored level, then the
light sensor's ramp, then the dim before iOS's first display-off): the user saw the logo get darker before
the lock screen. While the boot logo is held, a level from iOS is kept but not sent to the backlight; the
highest one is sent when the logo gives way to the lock screen (the latest may be the dim before
iOS's display-off, which the logo hold skips).

usage: python mk_logobl.py XNU_TREE   (after mk_camid.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	if (lv_logo_over) {
		lv_logo_over = false;
		if (lv_logo_pa != 0) {
			fb->fScaleWant = lv_logo_scale;
			fb->scanFrom(lv_logo_pa, lv_logo_stride);
		}
	}
	thread_call_enter(lv_logo_call);
''', '''	if (lv_logo_over) {
		lv_logo_over = false;
		if (lv_logo_pa != 0) {
			fb->fScaleWant = lv_logo_scale;
			fb->scanFrom(lv_logo_pa, lv_logo_stride);
		}
	}
	if (lv_logo_blheld) {                   /* lavender (mk_logobl.py): iOS's level, kept back under the logo */
		lv_logo_blheld = false;
		if (lv_bl_floor > fb->fBlLevel) {
			fb->fBlLevel = lv_bl_floor;     /* the highest one: the latest may be the dim before iOS's display-off */
		}
		IOLog("LV LOGO +%u ms: the backlight level iOS asked for under the logo goes out now\\n", lv_logo_since());
		if (fb->fBlCall != NULL) {
			thread_call_enter(fb->fBlCall);
		}
	}
	thread_call_enter(lv_logo_call);
''')
sub('''static volatile UInt32 lv_rewake;''', '''static bool lv_logo_blheld;             /* lavender (mk_logobl.py): a backlight level waits for the end of the logo */
static volatile UInt32 lv_rewake;''')
sub('''	if (fBlCall != NULL) {
		thread_call_enter(fBlCall);
	}
	return kIOReturnSuccess;
}
''', '''	if (lv_logo_state == 1) {
		lv_logo_blheld = true;          /* lavender (mk_logobl.py): not under the boot logo */
		if ((uint32_t)level > lv_bl_floor) {
			lv_bl_floor = (uint32_t)level;  /* the first lock screen gets the highest one, not the dim before iOS's off */
		}
		return kIOReturnSuccess;
	}
	if (fBlCall != NULL) {
		thread_call_enter(fBlCall);
	}
	return kIOReturnSuccess;
}
''')
open(path, 'w', newline='').write(s)
print('mk_logobl: ok')
