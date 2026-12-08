"""lavender: iOS's Apple logo stays on the panel until the lock screen has its wallpaper; a colour grid for
wake frames (patch 1319).

Boot on the panel was: the kernel splash, iOS's Apple logo (backboardd turns the display on and draws it),
~15 s of black (backboardd turns the display off again while SpringBoard starts), then the lock screen with
the clock on black until the poster delivered the wallpaper. An iPhone keeps the Apple logo until the
lock screen is complete. Now the framebuffer does the same:
- the display-off that follows the first display-on within a few seconds (the boot one) is not done: the
  frame shown then (iOS's logo) is copied into a buffer of the kernel's own and VIG0 scans it;
- when iOS turns the display on again, every frame it presents is checked at a 3x3 grid of points; while
  fewer than 6 are lit (the wallpaper not there yet) VIG0 keeps scanning the logo. The first frame with 6
  lit points, or lv_bootlogo ms after display on, ends it for good;
- iOS's idle timer for the lock screen started at its display-on, so a short tap on an empty spot of the
  lock screen (lv_bootlogo_tap) after the hold gives the lock screen its normal time before it sleeps;
- iOS still off after lv_bootlogo_max ms: the display goes off as it asked, the buffer is freed.

boot-args:
  lv_bootlogo=MS      the longest hold after iOS's display-on, ms (default 8000); 0 turns all of it off
  lv_bootlogo_max=MS  the longest hold from the boot display-off, ms (default 40000)
  lv_bootlogo_tap=Y   the tap at panel point 540,Y after the hold (default 1100); 0 = no tap
  lv_wakegrid=1       with lv_wakelog: every frame after a display change also logs its grid colours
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


rep('''/* lavender: lv_wakeramp (xnu/src/mk_wakeramp.py) */
static int lv_wakeramp_ms''', '''/* lavender (xnu/src/mk_bootlogo.py): iOS's logo until the wallpaper; lv_wakegrid */
static int lv_logo_ms = -1, lv_logo_max = 40000, lv_logo_tap = 1100, lv_wakegrid;
static int lv_logo_state;               /* 0 armed, 1 holding the logo, 2 done */
static bool lv_logo_over;               /* VIG0 scans the logo instead of iOS's frame */
static bool lv_logo_ios_on;             /* iOS turned the display on again during the hold */
static uint64_t lv_logo_t0, lv_logo_until, lv_logo_on1;
static uint64_t lv_logo_pa, lv_logo_phys;
static uint32_t lv_logo_stride;
static bool lv_logo_scale;
static IOBufferMemoryDescriptor *lv_logo_buf;
static thread_call_t lv_logo_call;
static const uint8_t *lv_shown_va;      /* the frame present() just showed */
static uint32_t lv_shown_stride;
extern "C" void sweet_hid_touch(int finger, int down, int x, int y);

static void
lv_logo_args(void)
{
	if (lv_logo_ms < 0) {
		lv_logo_ms = 8000;
		PE_parse_boot_argn("lv_bootlogo", &lv_logo_ms, sizeof(lv_logo_ms));
		PE_parse_boot_argn("lv_bootlogo_max", &lv_logo_max, sizeof(lv_logo_max));
		PE_parse_boot_argn("lv_bootlogo_tap", &lv_logo_tap, sizeof(lv_logo_tap));
		PE_parse_boot_argn("lv_wakegrid", &lv_wakegrid, sizeof(lv_wakegrid));
	}
}

static uint32_t
lv_logo_since(void)
{
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - lv_logo_t0, &ns);
	return (uint32_t)(ns / 1000000);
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

/* the frame on the panel now (iOS's logo) into a contiguous buffer of our own, panel-sized */
static bool
lv_logo_capture(AppleCLCD *fb)
{
	vm_size_t sz = (vm_size_t)fb->fRowBytes * fb->fHeight;
	if (lv_logo_buf == NULL) {
		lv_logo_buf = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(kernel_task,
		    kIODirectionInOut | kIOMemoryPhysicallyContiguous, sz, 0x00000000fffff000ull);
		if (lv_logo_buf == NULL) {
			return false;
		}
		lv_logo_phys = lv_logo_buf->getPhysicalSegment(0, NULL, kIOMemoryMapperNone);
	}
	uint8_t *dst = (uint8_t *)lv_logo_buf->getBytesNoCopy();
	bool ok = true;
	IOLockLock(fb->fLock);
	bool front = fb->fFlip[0] != NULL && fb->fScanPhys == fb->fFlipPhys[fb->fFlipIdx];
	if (front) {
		bcopy(fb->fFlip[fb->fFlipIdx]->getBytesNoCopy(), dst, sz);
	} else if (fb->fLastVA != NULL && fb->fScanPhys != fb->fBootSrc) {
		if (fb->fScaleOn) {
			bzero(dst, sz);
			sweet_fit_copy(dst, fb->fRowBytes, fb->fWidth, fb->fHeight, fb->fLogicalW, fb->fLogicalH,
			    fb->fLastVA, fb->fLastStride, (uint64_t)fb->fLastStride * fb->fLogicalH, fb->fLogicalW, fb->fLogicalH,
			    0, 0, 0, 0, (int32_t)fb->fLogicalW, (int32_t)fb->fLogicalH);
		} else {
			for (uint32_t y = 0; y < fb->fHeight; y++) {
				bcopy(fb->fLastVA + (uint64_t)y * fb->fLastStride, dst + (uint64_t)y * fb->fRowBytes, (size_t)fb->fWidth * 4);
			}
		}
	} else {
		ok = false;                     /* no iOS frame shown yet */
	}
	IOLockUnlock(fb->fLock);
	if (ok) {
		sweet_dcache_clean((vm_offset_t)dst, (unsigned)sz);
	}
	return ok;
}

/* after the hold: the display off iOS still wants, or a tap for the lock screen's idle timer; the buffer freed */
static void
lv_logo_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	IOSleep(100);                           /* VIG0 has left the logo buffer */
	if (!lv_logo_ios_on) {
		IOLockLock(fb->fLock);
		fb->fPowerOff = true;
		fb->fFadeStep = 0;
		IOLockUnlock(fb->fLock);
		fb->setPanelOn(false);
		lavender_ddr_screen(false);
		IOLog("LV LOGO +%u ms: iOS still wants the display off: off\\n", lv_logo_since());
	} else if (lv_logo_tap > 0) {
		IOSleep(300);
		sweet_hid_touch(9, 1, (int)fb->fWidth / 2, lv_logo_tap);
		IOSleep(80);
		sweet_hid_touch(9, 0, (int)fb->fWidth / 2, lv_logo_tap);
		IOLog("LV LOGO +%u ms: a tap at %u,%d: the lock screen's idle time starts now\\n", lv_logo_since(),
		    fb->fWidth / 2, lv_logo_tap);
	}
	if (fb->fScanPhys != lv_logo_phys && lv_logo_buf != NULL) {
		OSSafeReleaseNULL(lv_logo_buf);
		lv_logo_phys = 0;
	}
}

/* lavender: lv_wakeramp (xnu/src/mk_wakeramp.py) */
static int lv_wakeramp_ms''')

# display on / off requests
rep('''			int stayon = 0;
			int lvsleep = 0;''', '''			/* lavender (mk_bootlogo.py): the boot display-off is not done, iOS's logo stays */
			lv_logo_args();
			if (lv_logo_ms > 0 && lv_logo_state == 0 && fFB->fVig0 != NULL) {
				uint64_t now = mach_absolute_time(), win = 0;
				nanoseconds_to_absolutetime(5000000000ull, &win);
				if (!off && lv_logo_on1 == 0) {
					lv_logo_on1 = now;      /* the first display-on: iOS's logo */
				} else if (off && lv_logo_on1 != 0 && now - lv_logo_on1 < win && !fFB->fPowerOff) {
					lv_logo_state = 2;      /* one try */
					if (lv_logo_capture(fFB) && (lv_logo_call = thread_call_allocate(lv_logo_work, fFB)) != NULL) {
						char g[160];
						int lit = lv_grid((const uint8_t *)lv_logo_buf->getBytesNoCopy(), fFB->fRowBytes, fFB->fWidth, fFB->fHeight, g, sizeof(g));
						nanoseconds_to_absolutetime((uint64_t)lv_logo_max * 1000000ull, &win);
						lv_logo_t0 = now;
						lv_logo_until = now + win;
						lv_logo_ios_on = false;
						lv_logo_pa = 0;
						fFB->fScaleWant = false;
						fFB->scanFrom(lv_logo_phys, fFB->fRowBytes);
						lv_logo_over = true;
						lv_logo_state = 1;
						IOLog("LV LOGO: boot display-off not done, iOS's logo stays (grid %d lit:%s)\\n", lit, g);
						break;
					}
					IOLog("LV LOGO: no logo frame to keep\\n");
				}
			} else if (lv_logo_state == 1) {
				if (off) {
					lv_logo_ios_on = false;
					IOLog("LV LOGO +%u ms: display off not done, the logo stays\\n", lv_logo_since());
					break;
				}
				if (!lv_logo_ios_on) {
					uint64_t wait = 0, until;
					nanoseconds_to_absolutetime((uint64_t)lv_logo_ms * 1000000ull, &wait);
					until = mach_absolute_time() + wait;
					if (until < lv_logo_until) {
						lv_logo_until = until;
					}
					lv_logo_ios_on = true;
					IOLog("LV LOGO +%u ms: display on, the logo until the wallpaper (%d ms at most)\\n", lv_logo_since(), lv_logo_ms);
				}
			}
			int stayon = 0;
			int lvsleep = 0;''')

# present(): remember what was shown (direct and copy paths), then the check
rep('''void
AppleCLCD::present(const uint8_t *rec)
{''', '''/* after every presented frame (the swap path and the timer): the wake grid; the logo until the wallpaper */
static void
lv_logo_after(AppleCLCD *fb)
{
	if (lv_shown_va == NULL || !(lv_logo_state == 1 || (lv_wakegrid && lv_wakelog_left > 0))) {
		return;
	}
	char g[160];
	int lit = lv_grid(lv_shown_va, lv_shown_stride, fb->fWidth, fb->fHeight, g, sizeof(g));
	if (lv_wakegrid && lv_wake_say()) {
		IOLog("LV WAKE +%u ms: grid%s\\n", lv_wake_ms(), g);
	}
	if (lv_logo_state != 1) {
		return;
	}
	if (lit >= 6) {
		lv_logo_state = 2;              /* this frame is on the panel now */
		lv_logo_over = false;
		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
		thread_call_enter(lv_logo_call);
		return;
	}
	if (lv_logo_over && lv_logo_pa == 0) {
		IOLog("LV LOGO +%u ms: a frame without the wallpaper (%d of 9 lit), the logo stays\\n", lv_logo_since(), lit);
	}
	lv_logo_pa = fb->fScanPhys;
	lv_logo_stride = fb->fScanStride;
	lv_logo_scale = fb->fScaleOn;
	fb->fScaleWant = false;
	fb->scanFrom(lv_logo_phys, fb->fRowBytes);
	lv_logo_over = true;
}

void
AppleCLCD::present(const uint8_t *rec)
{''')

rep('''	fConsShown = false;
	if (directPresent(rec)) {''', '''	fConsShown = false;
	lv_shown_va = NULL;                     /* lavender: mk_bootlogo.py */
	if (directPresent(rec)) {
		IOLockLock(fLock);
		lv_shown_va = fLastVA;
		lv_shown_stride = fLastStride;
		IOLockUnlock(fLock);
		lv_logo_after(this);''')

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
	lv_logo_after(this);
}''')

rep('''	if (lv_ramp_state == 1 && now > lv_ramp_deadline) {
		lv_ramp_frame(true);            /* lavender (mk_wakeramp.py): no frames: light the panel anyway */
	}''', '''	if (lv_ramp_state == 1 && now > lv_ramp_deadline) {
		lv_ramp_frame(true);            /* lavender (mk_wakeramp.py): no frames: light the panel anyway */
	}
	if (lv_logo_state == 1 && now > lv_logo_until) {
		lv_logo_state = 2;              /* lavender (mk_bootlogo.py): no wallpaper in time: the frame as it is */
		IOLog("LV LOGO +%u ms: no wallpaper in time (iOS display %s), the logo goes\\n", lv_logo_since(),
		    lv_logo_ios_on ? "on" : "off");
		if (lv_logo_over) {
			lv_logo_over = false;
			if (lv_logo_pa != 0) {
				fb->fScaleWant = lv_logo_scale;
				fb->scanFrom(lv_logo_pa, lv_logo_stride);
			} else {
				fb->scanFrom(fb->fBootSrc, fb->fBootStride);
			}
		}
		thread_call_enter(lv_logo_call);
	}''')

open(path, 'w', newline='\n').write(s)
print('ok')
