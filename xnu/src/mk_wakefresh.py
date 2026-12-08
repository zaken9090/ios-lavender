"""lavender: the first frame after the display comes on is a new one (patch 1310).

Display on set fDirty, so the vsync timer showed fPending at its next tick: the last frame that
went the copy way, which may be long gone (a direct frame never updates fPending) or the fade
frame swapped while the panel was off. Users saw the background dark blue, black, then right
after waking.

boot-arg lv_wakefresh (default 1): on display on the panel keeps the kernel's black frame until
backboardd's first frame after waking; only if none comes in lv_wakefresh_ms (default 1000) is the
pending one shown, as before. lv_wakefresh=0: old way.
boot-arg lv_wakelog=N: the first N frames after each display change say how they went to the
panel ("LV WAKE" lines; direct frames with the colour at 1000,800).

usage: python mk_wakefresh.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def rep(old, new, count=1):
    global s
    assert s.count(old) == count, (old, s.count(old))
    s = s.replace(old, new)


# helpers, before the first AppleCLCD method that uses them (vsyncFired)
rep('''void
AppleCLCD::vsyncFired(OSObject *owner, IOTimerEventSource *sender)
{''', '''/* lavender: lv_wakefresh / lv_wakelog (xnu/src/mk_wakefresh.py) */
static int lv_wakefresh = -1, lv_wakefresh_ms = 1000, lv_wakelog;
static int lv_wakelog_left;
static uint64_t lv_wake_t0;     /* the last display change */
static uint64_t lv_wake_wait;   /* display on, no new frame yet: when to show the pending one */

static void
lv_wake_args(void)
{
	if (lv_wakefresh < 0) {
		lv_wakefresh = 1;
		PE_parse_boot_argn("lv_wakefresh", &lv_wakefresh, sizeof(lv_wakefresh));
		PE_parse_boot_argn("lv_wakefresh_ms", &lv_wakefresh_ms, sizeof(lv_wakefresh_ms));
		PE_parse_boot_argn("lv_wakelog", &lv_wakelog, sizeof(lv_wakelog));
	}
}

static uint32_t
lv_wake_ms(void)
{
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - lv_wake_t0, &ns);
	return (uint32_t)(ns / 1000000);
}

static bool
lv_wake_say(void)
{
	if (lv_wakelog_left <= 0) {
		return false;
	}
	lv_wakelog_left--;
	return true;
}

void
AppleCLCD::vsyncFired(OSObject *owner, IOTimerEventSource *sender)
{''')

# the timer: the pending frame only when no new one came in time
rep('''	bool flush = fb->fDirty && (count % fb->fFlushTicks) == 0;''',
    '''	if (lv_wake_wait != 0 && mach_absolute_time() > lv_wake_wait) {
		lv_wake_wait = 0;               /* lavender: no frame since display on: the pending one after all */
		fb->fDirty = true;
		if (lv_wake_say()) {
			IOLog("LV WAKE +%u ms: no new frame, the pending one\\n", lv_wake_ms());
		}
	}
	bool flush = fb->fDirty && (count % fb->fFlushTicks) == 0;''')
rep('''	if (rec != NULL) {
		fb->present(rec);
		IOFreeData(rec, SWEET_FB_SWAP_REC_SIZE);''', '''	if (rec != NULL) {
		if (lv_wake_say()) {
			IOLog("LV WAKE +%u ms: the timer shows the pending frame (surfaces %u %u)\\n", lv_wake_ms(),
			    ((const uint32_t *)(const void *)rec)[0x54 / 4], ((const uint32_t *)(const void *)rec)[0x58 / 4]);
		}
		fb->present(rec);
		IOFreeData(rec, SWEET_FB_SWAP_REC_SIZE);''')

# a direct frame is a new one
rep('''		fDirty = false;                                 /* (anything older not shown at all) */
		IOLockUnlock(fLock);''', '''		fDirty = false;                                 /* (anything older not shown at all) */
		lv_wake_wait = 0;                               /* lavender: mk_wakefresh.py */
		IOLockUnlock(fLock);''')

# a copy-way frame: new too (if it comes after display on)
rep('''	memcpy(fPending, rec, SWEET_FB_SWAP_REC_SIZE);
	fDirty = true;''', '''	memcpy(fPending, rec, SWEET_FB_SWAP_REC_SIZE);
	fDirty = true;
	if (!fPowerOff) {
		lv_wake_wait = 0;                       /* lavender: mk_wakefresh.py */
	}
	if (lv_wake_say()) {
		IOLog("LV WAKE +%u ms: a frame the copy way%s (surfaces %u %u)\\n", lv_wake_ms(), fPowerOff ? ", display off" : "",
		    get32(rec, 0x54), get32(rec, 0x58));
	}''')

# direct frames: which surface and its colour
rep('''					fScaleWant = scaled;
					scanFrom(pa, s->bytesPerRow);''', '''					fScaleWant = scaled;
					if (lv_wake_say() && s->height > 800 && s->width > 1000) {
						const volatile uint8_t *p = (const volatile uint8_t *)(va + s->offset + 800ull * s->bytesPerRow + 1000ull * 4);
						IOLog("LV WAKE +%u ms: direct surface %u (%s) at 1000,800 %u %u %u\\n", lv_wake_ms(), s->id, s->creator,
						    p[2], p[1], p[0]);
					}
					scanFrom(pa, s->bytesPerRow);''')

# kernel frames
rep('''	uint32_t idx = fFlipIdx ^ 1;
	sweet_dcache_clean''', '''	uint32_t idx = fFlipIdx ^ 1;
	if (lv_wake_say()) {
		IOLog("LV WAKE +%u ms: a kernel frame\\n", lv_wake_ms());   /* lavender: mk_wakefresh.py */
	}
	sweet_dcache_clean''')

# display on/off
rep('''				fFB->fFadeStep = 0;
				fFB->fDirty = true;     /* on: redraw the latest frame */''', '''				fFB->fFadeStep = 0;
				fFB->fDirty = true;     /* on: redraw the latest frame */
				/* lavender (mk_wakefresh.py): on: a new frame, the pending one only if none comes */
				lv_wake_args();
				lv_wake_t0 = mach_absolute_time();
				lv_wakelog_left = lv_wakelog;
				lv_wake_wait = 0;
				if (!off && lv_wakefresh) {
					uint64_t wait = 0;
					fFB->fDirty = false;
					nanoseconds_to_absolutetime((uint64_t)lv_wakefresh_ms * 1000000ull, &wait);
					lv_wake_wait = lv_wake_t0 + wait;
				}
				if (lv_wake_say()) {
					IOLog("LV WAKE: display %s, %s\\n", off ? "off" : "on",
					    off ? "" : lv_wakefresh ? "waiting for a new frame" : "the pending frame at the next tick");
				}''')

open(path, 'w', newline='\n').write(s)
print('ok')
