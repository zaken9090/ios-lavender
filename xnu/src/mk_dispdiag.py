r"""lavender: display diagnostics for the manual-test reports of 2026-12-10 (patch 1366).

Two reports that a screenshot cannot settle: "the top and the bottom of the lock screen flash right after boot and
darken in one step when the phone is locked and unlocked often, the middle is fine" and "the brightness slider
makes a big jump near 95 %". Nothing here changes what the phone does unless asked.

1. lv_bandlog=N: the first N frames (300 at most) after the display comes on, and after the logo gives way to the
   lock screen: the mean r+g+b of 48 points across the rows at 3, 9, 50, 91 and 97 % of the height, kept in memory
   and printed when the window is over (or the display goes off) as a line a frame:
       LVBAND i +ms: top top2 middle bottom2 bottom
   A band that changes in one frame where the middle ramps is a layer that came late; bands that ramp together
   while the eye saw a step put the step below the frame (scanout or backlight).
2. DIAG lv:wled RAW: the WLED holds the raw level RAW (1..4095) whatever iOS asks for, until lv:wled 0 - the
   panel's light against the battery's power, level by level.
3. DIAG lv:bllog N: N more lines of what iOS sets on the backlight (lv_bllog's budget is used up by the boot).

usage: python mk_dispdiag.py XNU_TREE   (after mk_vadc.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:60], s.count(old))
        s = s.replace(old, new)
    return s


p = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = patch(p, [(
    '''static int lv_logo_ms = -1, lv_logo_max = 60000, lv_wakegrid;
''',
    '''static int lv_logo_ms = -1, lv_logo_max = 60000, lv_wakegrid;
/* lavender (mk_dispdiag.py): the bands of the first frames; DIAG lv:wled, lv:bllog */
static void lv_band_arm(bool on, const char *why);
static volatile int lv_wled_hold = -1;          /* a raw WLED level held */
static volatile int lv_bllog_more;              /* that many more "SWEET BL" lines */
'''), (
    '''static void
lv_logo_end(AppleCLCD *fb)
{
''',
    '''static void
lv_logo_end(AppleCLCD *fb)
{
	lv_band_arm(true, "the logo ends");     /* lavender: mk_dispdiag.py */
'''), (
    '''/* after every presented frame (the swap path and the timer): the wake grid; the logo until the wallpaper */
static void
lv_logo_after(AppleCLCD *fb)
{
	bool armed = lv_logo_state == 0 && lv_logo_buf != NULL;
''',
    '''/*
 * lavender (mk_dispdiag.py): lv_bandlog=N - five bands of each of the first N frames after the display comes on
 * or the logo ends, printed afterwards ("LVBAND i +ms: a b c d e", the mean r+g+b of 48 points across the rows
 * at 3, 9, 50, 91 and 97 % of the height): does the top or the bottom change in one step where the middle ramps.
 */
#define LV_BAND_MAX     300
static int lv_bandlog = -1;
static volatile UInt32 lv_band_state;           /* 0 idle, 1 taking frames, 2 printing */
static uint32_t lv_band_n;
static uint64_t lv_band_t0;
static struct lv_band_row {
	uint32_t ms;
	uint16_t v[5];
} lv_band_rows[LV_BAND_MAX];
static thread_call_t lv_band_call;

static void
lv_band_print(__unused thread_call_param_t p0, __unused thread_call_param_t p1)
{
	for (uint32_t i = 0; i < lv_band_n && i < LV_BAND_MAX; i++) {
		const struct lv_band_row *r = &lv_band_rows[i];
		IOLog("LVBAND %u +%u ms: %u %u %u %u %u\\n", i, r->ms, r->v[0], r->v[1], r->v[2], r->v[3], r->v[4]);
		if ((i & 31) == 31) {
			IOSleep(20);            /* the log's reader keeps up */
		}
	}
	lv_band_n = 0;
	lv_band_state = 0;
}

static void
lv_band_arm(bool on, const char *why)
{
	if (lv_bandlog < 0) {
		lv_bandlog = 0;
		PE_parse_boot_argn("lv_bandlog", &lv_bandlog, sizeof(lv_bandlog));
		lv_bandlog = lv_bandlog < 0 ? 0 : lv_bandlog > LV_BAND_MAX ? LV_BAND_MAX : lv_bandlog;
		if (lv_bandlog > 0) {
			lv_band_call = thread_call_allocate(lv_band_print, NULL);
		}
	}
	if (lv_bandlog <= 0 || lv_band_call == NULL) {
		return;
	}
	if (on) {
		if (OSCompareAndSwap(0, 1, &lv_band_state)) {
			lv_band_n = 0;
			lv_band_t0 = mach_absolute_time();
			IOLog("LVBAND: %d frames from now (%s)\\n", lv_bandlog, why);
		}
	} else if (OSCompareAndSwap(1, 2, &lv_band_state)) {
		thread_call_enter(lv_band_call);
	}
}

static void
lv_band_frame(AppleCLCD *fb)
{
	static const uint8_t at[5] = { 3, 9, 50, 91, 97 };      /* per cent of the height */
	uint32_t n = lv_band_n;
	if (lv_band_state != 1 || lv_shown_va == NULL || n >= LV_BAND_MAX) {
		return;
	}
	struct lv_band_row *r = &lv_band_rows[n];
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - lv_band_t0, &ns);
	r->ms = (uint32_t)(ns / 1000000);
	for (uint32_t b = 0; b < 5; b++) {
		uint32_t y = fb->fHeight * at[b] / 100, sum = 0;
		for (uint32_t i = 0; i < 48; i++) {
			uint32_t x = (2 * i + 1) * fb->fWidth / 96;
			const volatile uint8_t *px = (const volatile uint8_t *)(lv_shown_va + (uint64_t)y * lv_shown_stride + (uint64_t)x * 4);
			sum += (uint32_t)px[0] + px[1] + px[2];
		}
		r->v[b] = (uint16_t)(sum / 48);
	}
	lv_band_n = n + 1;
	if (n + 1 >= (uint32_t)lv_bandlog && OSCompareAndSwap(1, 2, &lv_band_state)) {
		thread_call_enter(lv_band_call);
	}
}

/* after every presented frame (the swap path and the timer): the wake grid; the logo until the wallpaper */
static void
lv_logo_after(AppleCLCD *fb)
{
	bool armed = lv_logo_state == 0 && lv_logo_buf != NULL;
	lv_band_frame(fb);              /* lavender: mk_dispdiag.py */
'''), (
    '''				lv_wakelog_left = lv_wakelog;
''',
    '''				lv_wakelog_left = lv_wakelog;
				lv_band_arm(!off, "display on");        /* lavender: mk_dispdiag.py */
'''), (
    '''	uint32_t w = level == 0 ? 0 : (level > 0x7ff ? 0xfff : level * 2 + 1);
	int r = 0;
''',
    '''	uint32_t w = level == 0 ? 0 : (level > 0x7ff ? 0xfff : level * 2 + 1);
	int r = 0;

	if (lv_wled_hold > 0 && w != 0) {
		w = (uint32_t)lv_wled_hold & 0xfffu;    /* lavender (mk_dispdiag.py): DIAG lv:wled */
	}
'''), (
    '''		PE_parse_boot_argn("lv_bllog", &cap, sizeof(cap));
	}
	if (d == NULL || logs >= (uint32_t)cap) {
''',
    '''		PE_parse_boot_argn("lv_bllog", &cap, sizeof(cap));
	}
	if (lv_bllog_more > 0) {                /* lavender (mk_dispdiag.py): DIAG lv:bllog N, that many lines from now */
		cap = (int)logs + lv_bllog_more;
		lv_bllog_more = 0;
	}
	if (d == NULL || logs >= (uint32_t)cap) {
''')])

tail = '#endif /* SWEET */\n'
assert s.endswith(tail) and s.count(tail) == 1, s[-80:]
s = s[:-len(tail)] + '''
/* lavender (mk_dispdiag.py): DIAG lv:wled RAW and lv:bllog N (bsd/dev/sweet_usb.c) */
extern "C" int sweet_fb_wled_diag(int raw);
extern "C" void sweet_fb_bllog_diag(int lines);

int
sweet_fb_wled_diag(int raw)
{
	AppleCLCD *fb = sweet_cons_fb;
	lv_wled_hold = raw > 0 && raw <= 0xfff ? raw : -1;
	if (fb == NULL || !fb->fWled || fb->fBlSent == 0 || fb->fBlSent == ~0u) {
		return -1;                      /* no WLED, or the display is off: with the next level */
	}
	fb->wledLevel(fb->fBlSent);
	return 0;
}

void
sweet_fb_bllog_diag(int lines)
{
	lv_bllog_more = lines;
}
''' + tail
open(p, 'w', newline='').write(s)

p = f'{tree}/bsd/dev/sweet_usb.c'
s = patch(p, [(
    '''extern volatile int sweet_shot_busy;    /* lavender: mk_shotfreeze.py */
''',
    '''extern volatile int sweet_shot_busy;    /* lavender: mk_shotfreeze.py */
extern int sweet_fb_wled_diag(int raw);         /* SweetFramebuffer.cpp (mk_dispdiag.py) */
extern void sweet_fb_bllog_diag(int lines);
'''), (
    '''	} else if (strncmp(cmd, "lv:chg ", 7) == 0) {
''',
    '''	} else if (strncmp(cmd, "lv:wled ", 8) == 0) {
		int v[1] = { -1 };              /* (mk_dispdiag.py): DIAG, the WLED holds a raw level */
		if (ud_numbers(cmd + 8, v, 1) == 1 && v[0] <= 4095) {
			int wled_now = sweet_fb_wled_diag(v[0]);
			printf("LV USB: DIAG lv:wled: %s%d%s\\n", v[0] == 0 ? "iOS's level again (" : "raw level ", v[0],
			    v[0] == 0 ? ")" : wled_now == 0 ? " held" : " held from the next level on");
		} else {
			printf("LV USB: lv:wled RAW (1..4095 held, 0: iOS's level again)\\n");
		}
	} else if (strncmp(cmd, "lv:bllog ", 9) == 0) {
		int v[1] = { -1 };              /* (mk_dispdiag.py): DIAG, more lines of what iOS sets on the backlight */
		if (ud_numbers(cmd + 9, v, 1) == 1 && v[0] <= 100000) {
			sweet_fb_bllog_diag(v[0]);
			printf("LV USB: DIAG lv:bllog: %d more lines\\n", v[0]);
		} else {
			printf("LV USB: lv:bllog LINES\\n");
		}
	} else if (strncmp(cmd, "lv:chg ", 7) == 0) {
''')])
open(p, 'w', newline='').write(s)
print('ok')
