"""lavender: iOS's Apple logo stays on the panel until the lock screen has its wallpaper; a colour grid for
wake frames (patch 1319).

After boot the panel showed (run lo1, from the display-on of the lock screen): iOS's own Apple logo from
+1.5 s to +3.7 s (backboardd draws it), the lock screen without its wallpaper until +5.4 s (the poster
is late), the wallpaper, then at +6.8 s the dimming before sleep: iOS's idle timer runs from the
display-on, so the finished lock screen was seen for about 1.5 s. An iPhone keeps the Apple logo until the
lock screen is complete, and the lock screen then has its full time. Now the framebuffer does the same:
- once after boot, the first frame iOS presents that is the logo (the centre point white, the other 8
  points of a 3x3 grid dark) is copied into a buffer of the kernel's own (iOS itself keeps its logo
  while SpringBoard starts, run lo2: more than 8 s);
- after it, every frame iOS presents with fewer than 6 of the 9 points lit (no wallpaper yet) is not
  scanned: VIG0 keeps scanning the logo. The first frame with 6 lit points, lv_bootlogo ms after the first
  such frame, or lv_bootlogo_max ms after the logo ends it for good;
- iOS's idle timer runs from its display-on, before SpringBoard is up: without help the display went off
  0.5 s after the wallpaper came (run lo4, no tap), and a tap after the wallpaper came too late (lo3: iOS
  was already going to sleep). So a short tap on an empty spot of the lock screen (lv_bootlogo_tap) is made
  at the first lock-screen frame (still under the logo) and again when the wallpaper is there: the
  complete lock screen stays as long as after any wake.
A display-off during the hold ends it (no tap). No logo within 120 s of the first display-on: the buffer is
freed and nothing happens.

boot-args:
  lv_bootlogo=MS      the longest hold over the lock screen without its wallpaper, ms (default 6000); 0 = off
  lv_bootlogo_max=MS  the longest hold from iOS's logo frame, ms (default 40000)
  lv_bootlogo_tap=Y   the tap at panel point (width/2, Y) after the hold (default 1100); 0 = no tap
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
static volatile int lv_logo_state;      /* 0 armed (boot), 1 holding the logo, 2 done */
static bool lv_logo_over;               /* VIG0 scans the logo instead of iOS's frame */
static bool lv_logo_tapit;              /* the hold ended on the lock screen: tap */
static uint64_t lv_logo_t0, lv_logo_until, lv_logo_armed_until;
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
		lv_logo_ms = 6000;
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

/* how many of 3x3 grid points are lit (r+g+b > 60); their colours into out; *logo: the centre white, the rest dark */
static int
lv_grid(const uint8_t *va, uint32_t stride, uint32_t w, uint32_t h, char *out, size_t outlen, bool *logo)
{
	int lit = 0;
	size_t o = 0;
	bool white = false;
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
			if (gx == 1 && gy == 1 && r + g + b > 600) {
				white = true;
			}
			if (out != NULL && o + 16 < outlen) {
				o += (size_t)snprintf(out + o, outlen - o, " %u,%u,%u", r, g, b);
			}
		}
	}
	if (logo != NULL) {
		*logo = white && lit == 1;
	}
	return lit;
}

/* the frame on the panel now (iOS's logo) into our buffer, panel-sized */
static bool
lv_logo_capture(AppleCLCD *fb)
{
	vm_size_t sz = (vm_size_t)fb->fRowBytes * fb->fHeight;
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
		ok = false;
	}
	IOLockUnlock(fb->fLock);
	if (ok) {
		sweet_dcache_clean((vm_offset_t)dst, (unsigned)sz);
	}
	return ok;
}

/* after the hold: a tap for the lock screen's idle time; the buffer freed */
static void
lv_logo_work(thread_call_param_t p0, __unused thread_call_param_t p1)
{
	AppleCLCD *fb = (AppleCLCD *)p0;
	if (lv_logo_state == 1) {
		/* the first lock-screen frame (under the logo): iOS's idle timer runs since its display-on */
		if (lv_logo_tap > 0) {
			sweet_hid_touch(9, 1, (int)fb->fWidth / 2, lv_logo_tap);
			IOSleep(80);
			sweet_hid_touch(9, 0, (int)fb->fWidth / 2, lv_logo_tap);
			IOLog("LV LOGO +%u ms: a tap at %u,%d under the logo: the idle time starts again\\n", lv_logo_since(),
			    fb->fWidth / 2, lv_logo_tap);
		}
		return;
	}
	IOSleep(100);                           /* VIG0 has left the logo buffer */
	if (lv_logo_tapit && lv_logo_tap > 0) {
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

/* the hold ends: iOS's frame (if VIG0 scans the logo) back, then lv_logo_work */
static void
lv_logo_end(AppleCLCD *fb, bool tap)
{
	lv_logo_state = 2;
	lv_logo_tapit = tap;
	if (lv_logo_over) {
		lv_logo_over = false;
		if (lv_logo_pa != 0) {
			fb->fScaleWant = lv_logo_scale;
			fb->scanFrom(lv_logo_pa, lv_logo_stride);
		}
	}
	thread_call_enter(lv_logo_call);
}

/* lavender: lv_wakeramp (xnu/src/mk_wakeramp.py) */
static int lv_wakeramp_ms''')

# display on: the buffer ready (once); display off during the hold: it ends
rep('''			int stayon = 0;
			int lvsleep = 0;''', '''			lv_logo_args();                 /* lavender: mk_bootlogo.py */
			if (!off && lv_logo_state == 0 && lv_logo_ms > 0 && lv_logo_buf == NULL && fFB->fVig0 != NULL) {
				uint64_t win = 0;
				lv_logo_buf = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(kernel_task,
				    kIODirectionInOut | kIOMemoryPhysicallyContiguous, (vm_size_t)fFB->fRowBytes * fFB->fHeight, 0x00000000fffff000ull);
				lv_logo_call = thread_call_allocate(lv_logo_work, fFB);
				if (lv_logo_buf == NULL || lv_logo_call == NULL) {
					OSSafeReleaseNULL(lv_logo_buf);
					lv_logo_state = 2;
					IOLog("LV LOGO: no buffer, off\\n");
				} else {
					lv_logo_phys = lv_logo_buf->getPhysicalSegment(0, NULL, kIOMemoryMapperNone);
					nanoseconds_to_absolutetime(120000000000ull, &win);
					lv_logo_armed_until = mach_absolute_time() + win;
				}
			} else if (off && lv_logo_state == 1) {
				IOLog("LV LOGO +%u ms: display off during the hold, it ends\\n", lv_logo_since());
				lv_logo_end(fFB, false);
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
	bool armed = lv_logo_state == 0 && lv_logo_buf != NULL;
	if (lv_shown_va == NULL || !(armed || lv_logo_state == 1 || (lv_wakegrid && lv_wakelog_left > 0))) {
		return;
	}
	char g[160];
	bool logo = false;
	int lit = lv_grid(lv_shown_va, lv_shown_stride, fb->fWidth, fb->fHeight, g, sizeof(g), &logo);
	if (lv_wakegrid && lv_wake_say()) {
		IOLog("LV WAKE +%u ms: grid%s\\n", lv_wake_ms(), g);
	}
	if (armed && logo) {
		if (lv_logo_capture(fb)) {
			uint64_t wait = 0;
			lv_logo_t0 = mach_absolute_time();
			nanoseconds_to_absolutetime((uint64_t)lv_logo_max * 1000000ull, &wait);
			lv_logo_until = lv_logo_t0 + wait;
			lv_logo_pa = 0;
			lv_logo_over = false;
			lv_logo_state = 1;
			IOLog("LV LOGO: iOS's logo copied, it stays until the wallpaper (%d ms at most, %d over the lock screen)\\n",
			    lv_logo_max, lv_logo_ms);
		}
		return;
	}
	if (lv_logo_state != 1) {
		return;
	}
	if (lit >= 6) {
		lv_logo_over = false;           /* this frame is on the panel now */
		IOLog("LV LOGO +%u ms: the wallpaper is there (%d of 9 lit), the lock screen shown\\n", lv_logo_since(), lit);
		lv_logo_end(fb, true);
		return;
	}
	if (logo) {
		lv_logo_over = false;           /* iOS's logo itself */
		return;
	}
	if (lv_logo_pa == 0) {
		uint64_t wait = 0, until;       /* the first lock-screen frame: lv_bootlogo ms from now at most */
		nanoseconds_to_absolutetime((uint64_t)lv_logo_ms * 1000000ull, &wait);
		until = mach_absolute_time() + wait;
		if (until < lv_logo_until) {
			lv_logo_until = until;
		}
		thread_call_enter(lv_logo_call);        /* a tap now, before iOS's idle timer dims (run lo4) */
	}
	if (!lv_logo_over) {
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
		IOLog("LV LOGO +%u ms: no wallpaper in time, the lock screen shown as it is\\n", lv_logo_since());
		lv_logo_end(fb, true);          /* lavender (mk_bootlogo.py) */
	} else if (lv_logo_state == 0 && lv_logo_buf != NULL && now > lv_logo_armed_until) {
		IOLog("LV LOGO: no logo frame after boot, off\\n");
		lv_logo_end(fb, false);
	}''')

open(path, 'w', newline='\n').write(s)
print('ok')
