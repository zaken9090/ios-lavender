r"""lavender: the boot logo stays until the lock screen is whole and iOS has set its backlight level (patch 1357).

The logo gave way to the lock screen at the first frame with the wallpaper. With sweetbl=1 the user saw the
lock screen appear a little dark and get brighter a moment later: after its second display-on (the side
button under the logo, mk_logowake.py) iOS sets the backlight level about a second after the first whole
frame; until then the logo's end sent the highest level asked earlier (mk_logobl.py).

Now the logo stays
  - until the frames (nine sample points) have not become brighter for lv_logo_settle ms (default 300, 2 s
    at most; 0 = at the first frame with the wallpaper, as before), and
  - after a second display-on with a backlight level from iOS under the logo: until iOS raises the level
    again, lv_logo_blwait ms after the first whole frame at most (default 2500). That level goes out as it
    is; without it the highest earlier one, as before, and a level iOS sets in the next 5 s is reached in
    eight steps (240 ms) instead of one jump. (While SpringBoard is busy iOS raises the level seconds
    late or not before its display-off: run ls1210b.)
The vsync timer ends the wait when no frame comes any more (100 ms without one); the logo's end from here
happens once (lv_settle_done). Without that the frame path and the timer both ended it, lv_logo_work ran
twice at the same time and both released the logo's buffer: a kernel data abort 100 ms later (run cc1210a).
lv_logo_work's release is now one at a time as well.

usage: python mk_logosettle.py XNU_TREE   (after mk_logobl.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	if (logo != NULL) {
		*logo = white && lit == 1;
	}
	return lit;
}
''', '''	if (logo != NULL) {
		*logo = white && lit == 1;
	}
	return lit;
}

/*
 * lavender (xnu/src/mk_logosettle.py): the logo stays until the lock screen's frames have not become
 * brighter for lv_logo_settle ms (2 s at most) and, after iOS's second display-on, until iOS has raised its
 * backlight level again (lv_logo_blwait ms after the first whole frame at most). The vsync timer ends the
 * wait when no frame comes any more.
 */
static int lv_logo_settle = -1, lv_logo_blwait = 2500;
static uint32_t lv_settle_first, lv_settle_sum;
static uint64_t lv_settle_t0, lv_settle_due, lv_settle_max, lv_settle_blmax;
static uint64_t lv_settle_frame;        /* the last frame looked at: the timer acts only when none came for 100 ms */
static volatile UInt32 lv_settle_done;  /* the logo's end from here, once (the frame path and the vsync timer both ask) */
static bool lv_bl_seen;                 /* iOS set a backlight level under the logo */
static bool lv_bl_wait, lv_bl_rose;     /* iOS lit the display a second time under the logo; its level went up since */
static uint32_t lv_bl_low;              /* the lowest level since then */
static uint64_t lv_bl_soft;             /* the logo went without that level: until then a higher one comes in steps */

static bool
lv_logo_ready(uint64_t now)
{
	if (lv_settle_due == 0 || now < lv_settle_due) {
		return false;
	}
	return !lv_bl_wait || !lv_bl_seen || lv_bl_rose || now > lv_settle_blmax;
}

static void
lv_logo_settle_say(void)
{
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - lv_settle_t0, &ns);
	IOLog("LV LOGO +%u ms: the lock screen is whole (brightness %u -> %u, %u ms); iOS's backlight level: %s\\n", lv_logo_since(),
	    lv_settle_first, lv_settle_sum, (uint32_t)(ns / 1000000),
	    !lv_bl_wait || !lv_bl_seen ? "not waited for" : lv_bl_rose ? "set" : "none in time");
}

/* a frame with the wallpaper is behind the logo: may the logo go? */
static bool
lv_logo_settled(uint32_t w, uint32_t h)
{
	uint64_t now = mach_absolute_time(), t = 0;
	uint32_t sum = 0;
	if (lv_logo_settle < 0) {
		lv_logo_settle = 300;
		PE_parse_boot_argn("lv_logo_settle", &lv_logo_settle, sizeof(lv_logo_settle));
		PE_parse_boot_argn("lv_logo_blwait", &lv_logo_blwait, sizeof(lv_logo_blwait));
	}
	if (lv_logo_settle == 0) {
		return true;
	}
	lv_settle_frame = now;
	for (uint32_t i = 0; i < 9; i++) {
		uint32_t x = (2 * (i % 3) + 1) * w / 6, y = (2 * (i / 3) + 1) * h / 6;
		const volatile uint8_t *p = (const volatile uint8_t *)(lv_shown_va + (uint64_t)y * lv_shown_stride + (uint64_t)x * 4);
		sum += (uint32_t)p[0] + p[1] + p[2];
	}
	if (lv_settle_t0 == 0 || sum > lv_settle_sum + 8) {
		if (lv_settle_t0 == 0) {
			lv_settle_t0 = now;
			lv_settle_first = sum;
			nanoseconds_to_absolutetime(2000000000ull, &t);
			lv_settle_max = now + t;
			nanoseconds_to_absolutetime((uint64_t)(lv_logo_blwait > 0 ? lv_logo_blwait : 0) * 1000000ull, &t);
			lv_settle_blmax = now + t;
		}
		lv_settle_sum = sum;
		nanoseconds_to_absolutetime((uint64_t)lv_logo_settle * 1000000ull, &t);
		lv_settle_due = now + t < lv_settle_max ? now + t : lv_settle_max;
	}
	if (!lv_logo_ready(now) || !OSCompareAndSwap(0, 1, &lv_settle_done)) {
		return false;
	}
	lv_logo_settle_say();
	return true;
}

/* the vsync timer: no frame for 100 ms and nothing more to wait for */
static bool
lv_logo_settle_timer(uint64_t now)
{
	uint64_t gap = 0;
	nanoseconds_to_absolutetime(100000000ull, &gap);
	return lv_logo_ready(now) && now > lv_settle_frame + gap && OSCompareAndSwap(0, 1, &lv_settle_done);
}
''')
sub('''	if (lit >= 6 && !lv_rewake_hold()) {    /* lavender: mk_logowake.py */''',
    '''	if (lit >= 6 && !lv_rewake_hold() && lv_logo_settled(fb->fWidth, fb->fHeight)) {    /* lavender: mk_logowake.py, mk_logosettle.py */''')
sub('''	if (lv_logo_state == 1 && now > lv_logo_until) {
		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_logo_since());''',
    '''	if (lv_logo_state == 1 && lv_logo_settle_timer(now)) {
		lv_logo_settle_say();           /* lavender (mk_logosettle.py): the last frame is behind the logo */
		IOLog("LV LOGO +%u ms: the lock screen shown\\n", lv_logo_since());
		lv_logo_end(fb);
	} else if (lv_logo_state == 1 && now > lv_logo_until) {
		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_logo_since());''')
# iOS's level under the logo: did it go up after the second display-on?
sub('''		lv_logo_blheld = true;          /* lavender (mk_logobl.py): not under the boot logo */
''', '''		lv_logo_blheld = true;          /* lavender (mk_logobl.py): not under the boot logo */
		lv_bl_seen = true;              /* lavender (mk_logosettle.py) */
		if (lv_bl_wait && (uint32_t)level < lv_bl_low) {
			lv_bl_low = (uint32_t)level;
		} else if (lv_bl_wait && (uint32_t)level > lv_bl_low + 40) {
			lv_bl_rose = true;      /* iOS lights the backlight for its second period */
		}
''')
sub('''		if (lv_bl_floor > fb->fBlLevel) {
			fb->fBlLevel = lv_bl_floor;     /* the highest one: the latest may be the dim before iOS's display-off */''',
    '''		if (!lv_bl_rose) {
			uint64_t t = 0;                 /* (mk_logosettle.py) iOS's level may still come: in steps then */
			nanoseconds_to_absolutetime(5000000000ull, &t);
			lv_bl_soft = mach_absolute_time() + t;
		}
		if (!lv_bl_rose && lv_bl_floor > fb->fBlLevel) {        /* (mk_logosettle.py: iOS's new level as it is) */
			fb->fBlLevel = lv_bl_floor;     /* the highest one: the latest may be the dim before iOS's display-off */''')
sub('''				IOLog("LV LOGO +%u ms: display on again, the deferred off is dropped\\n", lv_logo_since());
''', '''				IOLog("LV LOGO +%u ms: display on again, the deferred off is dropped\\n", lv_logo_since());
				lv_bl_low = fFB->fBlLevel;      /* lavender (mk_logosettle.py): wait for iOS's backlight level */
				lv_bl_rose = false;
				lv_bl_wait = true;
''')
sub('''	if (!off && !ramp && level != fb->fBlSent && mach_absolute_time() > lv_sleep_hold) {
		fb->fBlSent = level;
''', '''	if (!off && !ramp && level != fb->fBlSent && mach_absolute_time() > lv_sleep_hold) {
		uint32_t from = fb->fBlSent;
		if (lv_bl_soft != 0 && mach_absolute_time() < lv_bl_soft && from != ~0u && level > from + 40) {
			lv_bl_soft = 0;                 /* lavender (mk_logosettle.py): iOS's level after the logo, in steps */
			for (uint32_t i = 1; i < 8 && !fb->fPowerOff; i++) {
				fb->setPanelLevel(from + (level - from) * i / 8);
				IOSleep(30);
			}
			if (fb->fPowerOff) {
				return;
			}
		}
		fb->fBlSent = level;
''')
sub('''	lv_logo_pa = fb->fScanPhys;
	lv_logo_stride = fb->fScanStride;
	lv_logo_scale = fb->fScaleOn;
''', '''	if (lv_settle_done || lv_logo_state != 1) {
		return;                         /* lavender (mk_logosettle.py): the timer ended the logo meanwhile */
	}
	lv_logo_pa = fb->fScanPhys;
	lv_logo_stride = fb->fScanStride;
	lv_logo_scale = fb->fScaleOn;
''')
sub('''	IOSleep(100);                           /* VIG0 has left the logo buffer */
	if (fb->fScanPhys != lv_logo_phys && lv_logo_buf != NULL) {
		OSSafeReleaseNULL(lv_logo_buf);
		lv_logo_phys = 0;
	}
''', '''	static volatile UInt32 freeing;         /* lavender (mk_logosettle.py): two calls at once released it twice */
	if (!OSCompareAndSwap(0, 1, &freeing)) {
		return;
	}
	IOSleep(100);                           /* VIG0 has left the logo buffer */
	if (fb->fScanPhys != lv_logo_phys && lv_logo_buf != NULL) {
		OSSafeReleaseNULL(lv_logo_buf);
		lv_logo_phys = 0;
	}
	freeing = 0;
''')
open(path, 'w', newline='').write(s)
print('mk_logosettle: ok')
