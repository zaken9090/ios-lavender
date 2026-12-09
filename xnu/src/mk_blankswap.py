"""lavender: no stale kernel frame on the panel, the wake lights a whole picture (patch 1350).

Seen by the user (2026-12-10, panel sleep on): the kernel console flashed after the boot logo, while the screen
faded out and sometimes at the side button; on wake the picture lit up in the middle first, top and bottom later.

1. A swap without a layer. backboardd sends one before every display-off (and one under the boot logo). The copy
   path composed nothing and showed its back buffer as it was: a frame from long ago - the console text of the
   boot, which the kernel had put there. Now such a frame is black, which is what iOS asked for.
2. Under the boot logo every frame of iOS went to the MDP first and the logo was put back right after it: when a
   panel refresh fell between the two, that frame was on the panel for one refresh. The flush of the MDP now
   waits until the logo code has looked at the frame, so only the last choice is latched.
3. The wake. backboardd's first frame after display-on is the first step of iOS's wake animation: only the middle
   third of the lock screen is lit (lv_wakegrid: top and bottom rows black). The second one follows about 215 ms
   later (the wallpaper goes back into a GPU texture in between) and is whole. The backlight came on with the
   first: the middle band stood there for a fifth of a second. Now the fade-in starts with the second new frame
   (lv_wakeramp_frame, default 2 now), or lv_wakeramp_settle (300) ms after the first if no other comes.
   To shorten that wait the Gold governor gets its touch boost at display-on, and the GPU starts at its high
   clock when its rail comes back (lv_gpu_wake_hi=0: not).

usage: python mk_blankswap.py XNU_TREE   (after mk_thermalact.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp', [(
    '''static bool lv_logo_over;               /* VIG0 scans the logo instead of iOS's frame */
''',
    '''static bool lv_logo_over;               /* VIG0 scans the logo instead of iOS's frame */
/* lavender (mk_blankswap.py): under the logo the MDP flush waits for lv_logo_after(); a layerless swap is black */
static bool lv_flush_hold, lv_flush_owed;
static uint32_t lv_copy_drawn, lv_blank_said;
extern "C" void lv_cpu_touch(void);             /* LavenderMetrics.cpp (mk_cpudvfs.py) */
'''), (
    '''	fVig0[0x24 / 4] = stride;
	__asm__ volatile("dsb sy" ::: "memory");
	fCtl0[0x18 / 4] = 0x20001;      /* flush VIG0 + CTL: latched at the next vsync */
	__asm__ volatile("dsb sy" ::: "memory");
''',
    '''	fVig0[0x24 / 4] = stride;
	__asm__ volatile("dsb sy" ::: "memory");
	if (lv_flush_hold) {
		lv_flush_owed = true;           /* (mk_blankswap.py: present() flushes once, after the logo code) */
	} else {
		fCtl0[0x18 / 4] = 0x20001;      /* flush VIG0 + CTL: latched at the next vsync */
		__asm__ volatile("dsb sy" ::: "memory");
	}
'''), (
    '''void
AppleCLCD::present(const uint8_t *rec)
{''',
    '''/* lavender (mk_blankswap.py): the one flush of a frame presented under the boot logo */
static void
lv_flush_release(AppleCLCD *fb)
{
	lv_flush_hold = false;
	if (lv_flush_owed) {
		lv_flush_owed = false;
		fb->fCtl0[0x18 / 4] = 0x20001;
		__asm__ volatile("dsb sy" ::: "memory");
	}
}

void
AppleCLCD::present(const uint8_t *rec)
{'''), (
    '''	fConsShown = false;
	lv_shown_va = NULL;                     /* lavender: mk_bootlogo.py */
''',
    '''	fConsShown = false;
	lv_shown_va = NULL;                     /* lavender: mk_bootlogo.py */
	lv_flush_owed = false;
	lv_flush_hold = lv_logo_state == 1 && fCtl0 != NULL;    /* (mk_blankswap.py) */
'''), (
    '''		lv_logo_after(this);
''',
    '''		lv_logo_after(this);
		lv_flush_release(this);         /* (mk_blankswap.py) */
		lv_ramp_frame(false);           /* (mk_blankswap.py, was in showDirect / showPending): mk_wakeramp.py */
'''), (
    '''	lv_logo_after(this);
}
''',
    '''	lv_logo_after(this);
	lv_flush_release(this);                 /* (mk_blankswap.py) */
	lv_ramp_frame(false);                   /* (mk_blankswap.py, was in showDirect / showPending): mk_wakeramp.py */
}
'''), (
    '''	uint8_t *dst = fFlip[0] != NULL ? backBuffer() : (uint8_t *)fPixels;
''',
    '''	uint8_t *dst = fFlip[0] != NULL ? backBuffer() : (uint8_t *)fPixels;
	lv_copy_drawn = 0;                      /* (mk_blankswap.py) */
'''), (
    '''			    s->width, s->height, sx, sy, dx, dy, w, h);
			s->release();
			continue;
''',
    '''			    s->width, s->height, sx, sy, dx, dy, w, h);
			lv_copy_drawn++;
			s->release();
			continue;
'''), (
    '''		if (src != 0 && bpe == 4) {
			for (int32_t y = 0; y < h; y++) {
				memcpy((void *)(dst + (uint64_t)(dy + y) * fRowBytes + (uint64_t)dx * 4),''',
    '''		if (src != 0 && bpe == 4) {
			lv_copy_drawn++;
			for (int32_t y = 0; y < h; y++) {
				memcpy((void *)(dst + (uint64_t)(dy + y) * fRowBytes + (uint64_t)dx * 4),'''), (
    '''	lv_shown_va = dst;                      /* lavender: mk_bootlogo.py */
	lv_shown_stride = fRowBytes;
''',
    '''	if (lv_copy_drawn == 0) {
		/* lavender (mk_blankswap.py): no layer: black, not whatever this back buffer last held */
		if (fFlip[0] != NULL) {
			bzero(dst, (size_t)fRowBytes * fHeight);
		} else {
			for (uint32_t y = 0; y < fHeight; y++) {
				volatile uint32_t *row = (volatile uint32_t *)(dst + (uint64_t)y * fRowBytes);
				for (uint32_t x = 0; x < fWidth; x++) {
					row[x] = 0;
				}
			}
		}
		if (lv_blank_said < 8) {
			lv_blank_said++;
			IOLog("SWEET FB: swap %u has no layer to show: a black frame\\n", get32(rec, 0x50));
		}
	}
	lv_shown_va = dst;                      /* lavender: mk_bootlogo.py */
	lv_shown_stride = fRowBytes;
'''), (
    '''static int lv_wakeramp_ms = -1, lv_wakeramp_frame = 1;
''',
    '''static int lv_wakeramp_ms = -1, lv_wakeramp_frame = 2;  /* (mk_blankswap.py: the second new frame is the whole one) */
static int lv_wakeramp_settle = 300;    /* ms after the first new frame: fade in though no other came */
static uint64_t lv_ramp_first, lv_ramp_settle_abs;
'''), (
    '''		PE_parse_boot_argn("lv_wakeramp_frame", &lv_wakeramp_frame, sizeof(lv_wakeramp_frame));
''',
    '''		PE_parse_boot_argn("lv_wakeramp_frame", &lv_wakeramp_frame, sizeof(lv_wakeramp_frame));
		PE_parse_boot_argn("lv_wakeramp_settle", &lv_wakeramp_settle, sizeof(lv_wakeramp_settle));
		nanoseconds_to_absolutetime((uint64_t)(lv_wakeramp_settle > 0 ? lv_wakeramp_settle : 0) * 1000000ull, &lv_ramp_settle_abs);
'''), (
    '''	if (!force && ++lv_ramp_frames < lv_wakeramp_frame) {
		return;
	}
''',
    '''	if (!force && ++lv_ramp_frames < lv_wakeramp_frame) {
		if (lv_ramp_frames == 1) {
			lv_ramp_first = mach_absolute_time();   /* (mk_blankswap.py) */
		}
		return;
	}
'''), (
    '''	if (lv_ramp_state == 1 && now > lv_ramp_deadline) {
''',
    '''	if (lv_ramp_state == 1 && (now > lv_ramp_deadline || (lv_ramp_frames > 0 && now > lv_ramp_first + lv_ramp_settle_abs))) {
'''), (
    '''		lv_wake_wait = 0;                       /* lavender: mk_wakefresh.py */
		lv_ramp_frame(false);                   /* lavender: mk_wakeramp.py */
''',
    '''		lv_wake_wait = 0;                       /* lavender: mk_wakefresh.py */
		/* (mk_blankswap.py: this frame counts for the fade-in when present() puts it on the panel) */
'''), (
    '''		lv_wake_wait = 0;                               /* lavender: mk_wakefresh.py */
		lv_ramp_frame(false);                           /* lavender: mk_wakeramp.py */
''',
    '''		lv_wake_wait = 0;                               /* lavender: mk_wakefresh.py */
		/* (mk_blankswap.py: this frame counts for the fade-in when present() puts it on the panel) */
'''), (
    '''				if (!off) {
					lv_rewake_on = lv_wake_t0;      /* lavender: mk_logowake.py */
				}
''',
    '''				if (!off) {
					lv_rewake_on = lv_wake_t0;      /* lavender: mk_logowake.py */
					lv_cpu_touch();                 /* lavender (mk_blankswap.py): the wake's frames at the top clock */
				}
''')])

patch(f'{tree}/iokit/Kernel/arm/TopazRpm.cpp', [(
    '''		} else if (!scr_off) {
			off_rounds = 0;
			if (lv_gpu_rail_low) {
				lv_gpu_rail(true);
			}
''',
    '''		} else if (!scr_off) {
			off_rounds = 0;
			if (lv_gpu_rail_low) {
				static int wake_hi = -1;
				lv_gpu_rail(true);
				if (wake_hi < 0) {
					wake_hi = 1;
					(void)PE_parse_boot_argn("lv_gpu_wake_hi", &wake_hi, sizeof(wake_hi));
				}
				if (wake_hi && !high && !lv_gpu_hot && !lv_gpu_ios_hot) {
					/* lavender (mk_blankswap.py): the wake's first frames at the high clock; the governor goes on from there */
					lv_gpu_clock(true);
					high = true;
					ups++;
				}
			}
''')])
print('mk_blankswap: ok')
