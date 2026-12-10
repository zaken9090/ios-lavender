r"""lavender: the backlight goes from the boot logo's level to iOS's in a short ramp (patch 1371).

The user's report (2026-12-10): on the first lock screen after boot, before it goes dark, "a blink of brightness
happens". Per-frame band sums (lv_bandlog, run bk1210b) show the picture steady from the logo's end to iOS's dim;
the backlight is not: the logo stands at the level the driver starts with (0x7ff) and iOS's level, held back
under the logo (mk_logobl.py), goes out in one step when the logo ends - 0x21f, 0x34d, 0x3f3 in three boots, a
drop to a quarter..half at the moment the lock screen appears. Only a later, higher level came in steps
(mk_logosettle.py).

Now the first level after the logo is reached in a ramp, up or (only at the logo's end) down - and never across the fade-out
before a display-off: lv_logo_blramp ms (default 400, 0 = one
step as before), a step every 25 ms.

usage: python mk_logoramp.py XNU_TREE   (after mk_wlanpower.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''		if (!lv_bl_rose) {
			uint64_t t = 0;                 /* (mk_logosettle.py) iOS's level may still come: in steps then */
			nanoseconds_to_absolutetime(5000000000ull, &t);
			lv_bl_soft = mach_absolute_time() + t;
		}
''', '''		{
			uint64_t t = 0;                 /* (mk_logosettle.py) iOS's level may still come: in steps then */
			nanoseconds_to_absolutetime(5000000000ull, &t); /* (mk_logoramp.py: the one sent now as well) */
			lv_bl_soft = mach_absolute_time() + t;
			nanoseconds_to_absolutetime(300000000ull, &t);  /* (a lower one only now, at the logo's end) */
			lv_bl_soft_down = mach_absolute_time() + t;
		}
''')
sub('''		if (lv_bl_soft != 0 && mach_absolute_time() < lv_bl_soft && from != ~0u && level > from + 40) {
			lv_bl_soft = 0;                 /* lavender (mk_logosettle.py): iOS's level after the logo, in steps */
			for (uint32_t i = 1; i < 8 && !fb->fPowerOff; i++) {
				fb->setPanelLevel(from + (level - from) * i / 8);
				IOSleep(30);
			}
''', '''		if (lv_bl_soft != 0 && mach_absolute_time() < lv_bl_soft && from != ~0u &&
		    (level > from + 40 || (from > level + 40 && mach_absolute_time() < lv_bl_soft_down))) {
			/* lavender (mk_logosettle.py, mk_logoramp.py): iOS's level after the logo in a ramp, up or once down */
			static int ramp_ms = -1;
			uint32_t steps;

			if (ramp_ms < 0) {
				ramp_ms = 400;
				PE_parse_boot_argn("lv_logo_blramp", &ramp_ms, sizeof(ramp_ms));
			}
			steps = ramp_ms <= 0 ? 1 : (uint32_t)ramp_ms / 25 > 80 ? 80 : (uint32_t)ramp_ms / 25;
			if (level > from) {
				lv_bl_soft = 0;         /* (a lower one first: iOS's higher level may still come, in a ramp too) */
			}
			lv_bl_soft_down = 0;            /* (iOS's dim before its display-off is not ours to stretch) */
			for (uint32_t i = 1; i < steps && !fb->fPowerOff && mach_absolute_time() > lv_sleep_hold; i++) {
				fb->setPanelLevel((uint32_t)((int32_t)from + ((int32_t)level - (int32_t)from) * (int32_t)i / (int32_t)steps));
				IOSleep(25);
			}
			if (mach_absolute_time() <= lv_sleep_hold) {
				return;                 /* (the fade-out before a display-off has begun: its levels now) */
			}
''')
sub('''static uint64_t lv_bl_soft;             /* the logo went without that level: until then a higher one comes in steps */
''', '''static uint64_t lv_bl_soft;             /* the logo went without that level: until then a higher one comes in steps */
static uint64_t lv_bl_soft_down;        /* (mk_logoramp.py) until then a lower one too: only right at the logo's end */
''')
open(p, 'w', newline='').write(s)
print('ok')
