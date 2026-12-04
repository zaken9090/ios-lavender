"""lavender: a frame is put on the panel and its holds handed over in one piece (patch 1260, sweetfb_plock=0: off).

User report 2026-12-04: a diagonal line with an artifact flickers on side swipes - the GPU's copy of a frame
(one full-screen quad, the seam of its two triangles the diagonal) landing in a scanout surface the panel
is showing. xnu 1259 still counts ~1 such write per backboardd life after patch_scanexcl.py.

Two threads put frames on the panel: the presenter (direct frames, showDirect) and the vsync timer
(frames that waited in fPending). Each calls present() outside any lock and only then moves the holds
(fShowHold / fRetireHold) under fLock. Interleaved, the panel can be left showing one thread's surface
while the other's bookkeeping lets go of that surface's hold: eagl then sees it not in use, picks it for
the next frame, and the GPU draws into what is on the panel. Now present() and the handover of the holds
are done under one lock in both threads, so the surface the MDP fetches last is the one held as shown.

usage: python mk_presentlock.py XNU_TREE   (after mk_scanrace2.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


fb = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
patch(fb, '''static AppleCLCD *sweet_cons_fb;''', '''static AppleCLCD *sweet_cons_fb;
static IOLock *sweet_present_lock;      /* lavender (mk_presentlock.py): present() + the holds' handover, one thread at a time */''')

patch(fb, '''	uint32_t sync = 0;
	if (!(PE_parse_boot_argn("sweetfb_sync", &sync, sizeof(sync)) && sync != 0) && (fQLock = IOLockAlloc()) != NULL) {''', '''	uint32_t sync = 0;
	{
		uint32_t plock = 1;             /* lavender: boot-arg sweetfb_plock=0 (mk_presentlock.py) */
		(void)PE_parse_boot_argn("sweetfb_plock", &plock, sizeof(plock));
		if (plock != 0 && sweet_present_lock == NULL) {
			sweet_present_lock = IOLockAlloc();
		}
	}
	if (!(PE_parse_boot_argn("sweetfb_sync", &sync, sizeof(sync)) && sync != 0) && (fQLock = IOLockAlloc()) != NULL) {''')

# the presenter: from present() to the handover of the holds
patch(fb, '''		uint64_t waited = mach_absolute_time(), wns = 0;  /* (present waits for the GPU too) */
		present(rec);''', '''		uint64_t waited = mach_absolute_time(), wns = 0;  /* (present waits for the GPU too) */
		if (sweet_present_lock != NULL) {
			IOLockLock(sweet_present_lock);         /* lavender: mk_presentlock.py */
		}
		present(rec);''')
patch(fb, '''		memcpy(fShowHold, held, sizeof(held));
		bzero(fRetireHold, sizeof(fRetireHold));
		IOLockUnlock(fLock);
		sweet_hold_set(shown, false);''', '''		memcpy(fShowHold, held, sizeof(held));
		bzero(fRetireHold, sizeof(fRetireHold));
		IOLockUnlock(fLock);
		if (sweet_present_lock != NULL) {
			IOLockUnlock(sweet_present_lock);       /* lavender: mk_presentlock.py */
		}
		sweet_hold_set(shown, false);''')

# the vsync timer's frame
patch(fb, '''	if (rec != NULL) {
		fb->present(rec);
		IOFreeData(rec, SWEET_FB_SWAP_REC_SIZE);
		IOLockLock(fb->fLock);
		memcpy(fb->fRetireHold, fb->fShowHold, sizeof(taken));
		memcpy(fb->fShowHold, taken, sizeof(taken));
		IOLockUnlock(fb->fLock);
	}''', '''	if (rec != NULL) {
		if (sweet_present_lock != NULL) {
			IOLockLock(sweet_present_lock);         /* lavender: mk_presentlock.py */
		}
		fb->present(rec);
		IOFreeData(rec, SWEET_FB_SWAP_REC_SIZE);
		IOLockLock(fb->fLock);
		SweetSurface *stale[4];
		memcpy(stale, fb->fRetireHold, sizeof(stale));  /* (not let go yet: their tick has not come) */
		memcpy(fb->fRetireHold, fb->fShowHold, sizeof(taken));
		memcpy(fb->fShowHold, taken, sizeof(taken));
		IOLockUnlock(fb->fLock);
		if (sweet_present_lock != NULL) {
			IOLockUnlock(sweet_present_lock);
		}
		sweet_hold_set(stale, false);
	}''')
print('ok')
