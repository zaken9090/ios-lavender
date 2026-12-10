r"""lavender: the boot logo stays until the lock screen has faded in (patch 1357).

The logo gave way to the lock screen at the first frame with the wallpaper. iOS fades the lock screen in
after a wake, so the user saw it appear a little dark and get brighter a moment later. Now the logo stays
until the frames (nine sample points) have not become brighter for lv_logo_settle ms (default 300; 0 = as
before), 2 s at most. When iOS stops drawing, the vsync timer ends the wait and shows the last frame.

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
 * lavender (xnu/src/mk_logosettle.py): iOS fades the lock screen in after a wake. The logo stays until the
 * frames have not become brighter for lv_logo_settle ms (2 s at most); the vsync timer ends the wait when
 * no frame comes any more.
 */
static int lv_logo_settle = -1;
static uint32_t lv_settle_first, lv_settle_sum;
static uint64_t lv_settle_t0, lv_settle_due, lv_settle_max;

static void
lv_logo_settle_say(void)
{
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - lv_settle_t0, &ns);
	IOLog("LV LOGO +%u ms: the lock screen has faded in (brightness %u -> %u in %u ms)\\n", lv_logo_since(),
	    lv_settle_first, lv_settle_sum, (uint32_t)(ns / 1000000));
}

/* a frame with the wallpaper is behind the logo: has the fade-in ended? */
static bool
lv_logo_settled(uint32_t w, uint32_t h)
{
	uint64_t now = mach_absolute_time(), t = 0;
	uint32_t sum = 0;
	if (lv_logo_settle < 0) {
		lv_logo_settle = 300;
		PE_parse_boot_argn("lv_logo_settle", &lv_logo_settle, sizeof(lv_logo_settle));
	}
	if (lv_logo_settle == 0) {
		return true;
	}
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
		}
		lv_settle_sum = sum;
		nanoseconds_to_absolutetime((uint64_t)lv_logo_settle * 1000000ull, &t);
		lv_settle_due = now + t < lv_settle_max ? now + t : lv_settle_max;
	}
	if (now < lv_settle_due) {
		return false;
	}
	lv_logo_settle_say();
	return true;
}
''')
sub('''	if (lit >= 6 && !lv_rewake_hold()) {    /* lavender: mk_logowake.py */''',
    '''	if (lit >= 6 && !lv_rewake_hold() && lv_logo_settled(fb->fWidth, fb->fHeight)) {    /* lavender: mk_logowake.py, mk_logosettle.py */''')
sub('''	if (lv_logo_state == 1 && now > lv_logo_until) {
		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_logo_since());''',
    '''	if (lv_logo_state == 1 && lv_settle_due != 0 && now > lv_settle_due) {
		lv_logo_settle_say();           /* lavender (mk_logosettle.py): no frame since; the last one is behind the logo */
		IOLog("LV LOGO +%u ms: the lock screen shown\\n", lv_logo_since());
		lv_logo_end(fb);
	} else if (lv_logo_state == 1 && now > lv_logo_until) {
		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_logo_since());''')
open(path, 'w', newline='').write(s)
print('mk_logosettle: ok')
