"""lavender: the boot logo stays until the lock screen has its wallpaper; a colour grid for wake frames
(patch 1319).

After boot, iOS turns the display on with the lock screen at once, but the poster (PosterBoard /
CollectionsPoster) delivers the wallpaper later: the user saw the clock on black for about a second.
An iPhone keeps the Apple logo until the lock screen is complete. Now the framebuffer does the same:
from the first display-on after boot, every frame iOS presents is checked at a 3x3 grid of points; while
fewer than 6 of them are lit (the wallpaper not there yet), VIG0 scans the boot splash (the kernel's
Apple logo) instead. The first frame with 6 lit points, or the time limit, ends it for good. A display-off
before that (backboardd turns the display off once early in boot) re-arms it for the next display-on.

boot-args:
  lv_bootlogo=MS   the longest hold, ms (default 8000); 0 turns it off
  lv_wakegrid=1    with lv_wakelog: every frame after a display change also logs its grid colours
                   ("LV WAKE +N ms: grid r,g,b x9 (top row first)") - for wake/lock fades

usage: python mk_bootlogo.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''/* lavender: lv_wakeramp (xnu/src/mk_wakeramp.py) */''', '''/* lavender (xnu/src/mk_bootlogo.py): the boot logo until the wallpaper; lv_wakegrid */
static int lv_logo_ms = -1, lv_wakegrid;
static int lv_logo_state;               /* 0 armed, 1 holding the logo, 2 done */
static bool lv_logo_over;               /* the logo is scanned instead of the frame */
static uint64_t lv_logo_until, lv_logo_pa;
static uint32_t lv_logo_stride;
static bool lv_logo_scale;
static const uint8_t *lv_shown_va;      /* the frame present() just showed */
static uint32_t lv_shown_stride;

static void
lv_logo_args(void)
{
	if (lv_logo_ms < 0) {
		lv_logo_ms = 8000;
		PE_parse_boot_argn("lv_bootlogo", &lv_logo_ms, sizeof(lv_logo_ms));
		PE_parse_boot_argn("lv_wakegrid", &lv_wakegrid, sizeof(lv_wakegrid));
	}
}

/* how many of 3x3 grid points are lit (r+g+b > 60); their colours into out */
static int
lv_grid(const uint8_t *va, uint32_t stride, uint32_t w, uint32_t h, char *out, size_t outlen)
{
	int lit = 0;
	size_t o = 0;
	if (out != NULL && outlen != 0) {
		out[0] = 0;
	}
	for (uint32_t gy = 0; gy < 3; gy++) {
		for (uint32_t gx = 0; gx < 3; gx++) {
			uint32_t x = (2 * gx + 1) * w / 6, y = (2 * gy + 1) * h / 6;
			const volatile uint8_t *p = (const volatile uint8_t *)(va + (uint64_t)y * stride + (uint64_t)x * 4);
			uint32_t r = p[2], g = p[1], b = p[0];
			if (r + g + b > 60) {
				lit++;
			}
			if (out != NULL && o + 16 < outlen) {
				o += (size_t)snprintf(out + o, outlen - o, " %u,%u,%u", r, g, b);
			}
		}
	}
	return lit;
}

/* lavender: lv_wakeramp (xnu/src/mk_wakeramp.py) */''')

# display on / off: arm the hold
rep('''				if (lv_wake_say()) {
					IOLog("LV WAKE: display %s, %s\\n", off ? "off" : "on",''', '''				lv_logo_args();                 /* lavender: mk_bootlogo.py */
				if (!off && lv_logo_ms > 0 && lv_logo_state == 0 && fFB->fVig0 != NULL && fFB->fBootSrc != 0) {
					uint64_t wait = 0;
					char g[160];
					nanoseconds_to_absolutetime((uint64_t)lv_logo_ms * 1000000ull, &wait);
					lv_logo_until = lv_wake_t0 + wait;
					lv_logo_state = 1;
					lv_logo_over = false;
					int lit = fFB->fPixels ? lv_grid((const uint8_t *)fFB->fPixels, fFB->fRowBytes, fFB->fWidth, fFB->fHeight, g, sizeof(g)) : -1;
					IOLog("LV LOGO: display on, the boot logo until the wallpaper (%d ms at most; splash grid %d lit:%s)\\n",
					    lv_logo_ms, lit, lit >= 0 ? g : "");
				} else if (off && lv_logo_state == 1) {
					lv_logo_state = 0;      /* off again before the wallpaper: armed for the next display-on */
					lv_logo_over = false;
				}
				if (lv_wake_say()) {
					IOLog("LV WAKE: display %s, %s\\n", off ? "off" : "on",''')

# present(): remember what was shown (direct and copy paths), the wake grid
rep('''	fConsShown = false;
	if (directPresent(rec)) {''', '''	fConsShown = false;
	lv_shown_va = NULL;                     /* lavender: mk_bootlogo.py */
	if (directPresent(rec)) {
		IOLockLock(fLock);
		lv_shown_va = fLastVA;
		lv_shown_stride = fLastStride;
		IOLockUnlock(fLock);''')

rep('''	if (fFlip[0] != NULL) {
		flipBack();
	} else if (fVig0 != NULL && fScanPhys != fBootSrc) {
		scanFrom(fBootSrc, fBootStride);        /* lavender: the composed frame, complete */
	}
}''', '''	lv_shown_va = dst;                      /* lavender: mk_bootlogo.py */
	lv_shown_stride = fRowBytes;
	if (fFlip[0] != NULL) {
		flipBack();
	} else if (fVig0 != NULL && fScanPhys != fBootSrc) {
		scanFrom(fBootSrc, fBootStride);        /* lavender: the composed frame, complete */
	}
}''')

# vsync: after a present, logo or frame; the time limit
rep('''		fb->present(rec);
		IOFreeData(rec, SWEET_FB_SWAP_REC_SIZE);''', '''		fb->present(rec);
		IOFreeData(rec, SWEET_FB_SWAP_REC_SIZE);
		/* lavender (mk_bootlogo.py): the wake grid; the boot logo until a frame has the wallpaper */
		if (lv_shown_va != NULL && (lv_logo_state == 1 || (lv_wakegrid && lv_wakelog_left > 0))) {
			char g[160];
			int lit = lv_grid(lv_shown_va, lv_shown_stride, fb->fWidth, fb->fHeight, g, sizeof(g));
			if (lv_wakegrid && lv_wake_say()) {
				IOLog("LV WAKE +%u ms: grid%s\\n", lv_wake_ms(), g);
			}
			if (lv_logo_state == 1) {
				if (lit >= 6) {
					lv_logo_state = 2;
					lv_logo_over = false;
					IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_wake_ms(), lit);
				} else {
					if (!lv_logo_over) {
						IOLog("LV LOGO +%u ms: a frame without the wallpaper (%d of 9 lit), the logo stays\\n", lv_wake_ms(), lit);
					}
					lv_logo_pa = fb->fScanPhys;
					lv_logo_stride = fb->fScanStride;
					lv_logo_scale = fb->fScaleOn;
					fb->fScaleWant = false;
					fb->scanFrom(fb->fBootSrc, fb->fBootStride);
					lv_logo_over = true;
				}
			}
		}''')

rep('''	if (lv_ramp_state == 1 && now > lv_ramp_deadline) {
		lv_ramp_frame(true);            /* lavender (mk_wakeramp.py): no frames: light the panel anyway */
	}''', '''	if (lv_ramp_state == 1 && now > lv_ramp_deadline) {
		lv_ramp_frame(true);            /* lavender (mk_wakeramp.py): no frames: light the panel anyway */
	}
	if (lv_logo_state == 1 && now > lv_logo_until) {
		lv_logo_state = 2;              /* lavender (mk_bootlogo.py): no wallpaper in time: the frame as it is */
		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_wake_ms());
		if (lv_logo_over) {
			lv_logo_over = false;
			fb->fScaleWant = lv_logo_scale;
			fb->scanFrom(lv_logo_pa, lv_logo_stride);
		}
	}''')

open(path, 'w', newline='\n').write(s)
print('ok')
