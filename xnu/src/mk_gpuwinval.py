"""lavender: kernel-memory IOSurfaces the GPU draws into go to the GPU as they are; a CPU lock from
another process waits for the GPU and drops the CPU cache's copy of them (patch 1209).

App opens and closes (runs slw1-slw4, 2026-11-30): 40-50 frames of backboardd a run take 55-100 ms,
nearly all in "copy-out": a full-screen 1125x2436 target (the app snapshot CoreAnimation renders for
SpringBoard) read back by glReadPixels, 11 MB through an uncached GPU buffer, every time it is drawn.
These targets are kernel-memory IOSurfaces; giving them to the GPU as they are (lv_smmu_surf bit 0,
eagl then blits the frame into the surface's own memory) made the app switcher's cards black (sxt3):
the reader (SpringBoard, CPU) saw what its cache still held of the surface, not what the GPU wrote.

Here, like a non-coherent SoC's IOSurface lock:
  - eagl names the surfaces it has the GPU write into (IOSurface value "lv-gpuw" = 1, set by the
    task that draws: userland/gpu/patch_gpuwrote.py);
  - a lock (IOSurfaceLock trap) of such a surface for reading, or by any OTHER task, when the GPU has been given it since
    the last time (its "drawn" fence moved), waits for that submission (up to 100 ms, as the display
    does) and then cleans + invalidates the surface's lines in this CPU's cache (dc civac by its kernel
    address); the drawing task's own write locks (eagl moves the seed with one right after each blit) skip it
    (gw1: with every own lock skipped the switcher cards were black - backboardd itself reads the
    snapshots with read-only locks, eagl's texture fill);
  - lv_smmu_surf default 3 (kernel-memory surfaces to the GPU as they are, as wrapped ones already go).

Surfaces from the GPU pool (the display's) carry the IOSurface value "lv-pool" = true, so that eagl
sends frames to spare scanout surfaces for those only (gw2: the mirrored snapshots went there - black).

Boot-args:
  lv_surf_inval=1     the lock-time wait + invalidate (0: off - with lv_smmu_surf=3 the cards go black)
  lv_surf_inval_log=N the first N events (value set, locks) on such surfaces, a line each (default 0)
  lv_smmu_surf=3      (mk_smmusurf.py bits; 2 = the old default: kernel-memory surfaces copied by eagl)
Line: "SWEET SURF: gpu-written surface N (W x H, K KB) made fresh for TASK: waited U us, cache V us"
(the first 16), and "SWEET SURF: gpu-written: N made fresh in T ms" every 10 s when there were any.

usage: python mk_gpuwinval.py XNU_TREE   (after mk_mixcore.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


h = f'{tree}/iokit/Kernel/arm/SweetSurface.h'
patch(h, '''	uint32_t                  showID;       /* lavender: IOSurface value "lv-show" - the surface shown in this one's place (mk_scanout.py) */
''', '''	uint32_t                  showID;       /* lavender: IOSurface value "lv-show" - the surface shown in this one's place (mk_scanout.py) */
	int                       gpuWriter;    /* lavender: pid of the task that has the GPU draw into it (value "lv-gpuw"), mk_gpuwinval.py */
	uint32_t                  freshFence;   /* lavender: the "drawn" fence its CPU cache lines were last dropped for */
''')
patch(h, '''drawn = 0; showID = 0;''', '''drawn = 0; showID = 0; gpuWriter = 0; freshFence = 0;''')

c = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
patch(c, '''#include <sys/proc.h>
''', '''#include <sys/proc.h>
static void lv_fresh_note(SweetSurface *s, const char *what, uint32_t fence);  /* lavender: mk_gpuwinval.py */
static void lv_pool_mark(SweetSurface *s);                                      /* lavender: mk_gpuwinval.py */
''')
patch(c, '''			s->mapCache = kIOMapDefaultCache;       /* (the descriptor says write-combined) */
			if (!sweet_surface_publish(s)) {
				ret = kIOReturnNoResources;
			}
''', '''			s->mapCache = kIOMapDefaultCache;       /* (the descriptor says write-combined) */
			if (!sweet_surface_publish(s)) {
				ret = kIOReturnNoResources;
			} else {
				lv_pool_mark(s);                /* lavender: value "lv-pool" (mk_gpuwinval.py) */
			}
''')
patch(c, '''			if (key->isEqualTo("lv-show")) {                /* lavender: mk_scanout.py */
''', '''			if (key->isEqualTo("lv-gpuw")) {                /* lavender: mk_gpuwinval.py */
				OSNumber *w = OSDynamicCast(OSNumber, array->getObject(0));
				s->gpuWriter = w != NULL && w->unsigned32BitValue() != 0 ? proc_selfpid() : 0;
				lv_fresh_note(s, "lv-gpuw set", 0);
			}
			if (key->isEqualTo("lv-show")) {                /* lavender: mk_scanout.py */
''')
patch(c, '''IOReturn
IOSurfaceRootUserClient::trapLock(void *id, __unused void *options, void *seedOut,
    void *, void *, void *)
{
	SweetSurface *s = sweet_surface_held(fLock, fRefs, (uint32_t)(uintptr_t)id);
	if (s == NULL) {
		return kIOReturnNotFound;
	}
''', '''/*
 * lavender (mk_gpuwinval.py): a surface the GPU draws into (value "lv-gpuw"), locked by a task other
 * than the one that has it drawn: wait for the GPU's last submission that named it, then drop what this
 * CPU's cache holds of it (clean + invalidate), so the reader sees what the GPU wrote. Once per fence.
 */
bool topaz_surface_drawn(SweetSurface *surface, uint64_t milliseconds);   /* RedwoodGPU.cpp */
extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);  /* osfmk/arm/caches.c: dc civac */
static uint32_t lv_fresh_on = 99, lv_fresh_told, lv_fresh_n, lv_fresh_log = 99, lv_fresh_logged;
static uint64_t lv_fresh_abs, lv_fresh_said;

/*
 * A surface from the GPU pool (the display's) says so: IOSurface value "lv-pool" = true. eagl sends a
 * frame to a spare scanout surface only for those (patch_scanout.py); before kernel-memory targets were
 * mirrored every big mirrored target was one, and app snapshots went to scanout surfaces (gw2: black cards).
 */
static void
lv_pool_mark(SweetSurface *s)
{
	IOLockLock(sweet_surface_lock);
	if (s->values == NULL) {
		s->values = OSDictionary::withCapacity(4);
	}
	if (s->values != NULL) {
		s->values->setObject("lv-pool", kOSBooleanTrue);
		sweet_values_changed(s);
	}
	IOLockUnlock(sweet_surface_lock);
}

/* boot-arg lv_surf_inval_log=N: the first N events on surfaces named "lv-gpuw" (set, locks), for tracing */
static void
lv_fresh_note(SweetSurface *s, const char *what, uint32_t fence)
{
	if (lv_fresh_log == 99) {
		lv_fresh_log = 0;
		(void)PE_parse_boot_argn("lv_surf_inval_log", &lv_fresh_log, sizeof(lv_fresh_log));
	}
	if (lv_fresh_logged >= lv_fresh_log) {
		return;
	}
	lv_fresh_logged++;
	char name[24];
	proc_selfname(name, sizeof(name));
	IOLog("SWEET SURF: lv-gpuw %s: surface %u (%u x %u) by %s pid %d, writer %d, drawn %u fresh %u, pool %d wrapped %d\\n",
	    what, s->id, s->width, s->height, name, proc_selfpid(), s->gpuWriter, fence, s->freshFence, s->gpuPool, s->wrapped);
}

static void
lv_surface_fresh(SweetSurface *s, bool readOnly)
{
	uint32_t fence = s->drawn;

	if (s->gpuWriter != 0) {
		lv_fresh_note(s, readOnly ? "read lock" : "write lock", fence);
	}

	if (lv_fresh_on == 99) {
		lv_fresh_on = 1;
		(void)PE_parse_boot_argn("lv_surf_inval", &lv_fresh_on, sizeof(lv_fresh_on));
	}
	if (!lv_fresh_on || s->gpuWriter == 0 || (s->gpuWriter == proc_selfpid() && !readOnly) || s->gpuPool || s->wrapped ||
	    fence == 0 || fence == s->freshFence) {
		return;
	}
	uint64_t t0 = mach_absolute_time(), t1, t2, ns;
	(void)topaz_surface_drawn(s, 100);
	t1 = mach_absolute_time();
	uintptr_t va = s->kernelAddress();
	uint64_t len = round_page_64(s->allocSize);
	if (va != 0 && len != 0 && len < (1ull << 31)) {
		sweet_dcache_flush((vm_offset_t)va, (unsigned)len);
	}
	t2 = mach_absolute_time();
	s->freshFence = fence;
	lv_fresh_n++;
	lv_fresh_abs += t2 - t0;
	if (lv_fresh_told++ < 16) {
		uint64_t w, f;
		char name[24];
		proc_selfname(name, sizeof(name));
		absolutetime_to_nanoseconds(t1 - t0, &w);
		absolutetime_to_nanoseconds(t2 - t1, &f);
		IOLog("SWEET SURF: gpu-written surface %u (%u x %u, %u KB) made fresh for %s: waited %llu us, cache %llu us\\n",
		    s->id, s->width, s->height, s->allocSize >> 10, name, w / 1000, f / 1000);
	}
	absolutetime_to_nanoseconds(t2 - lv_fresh_said, &ns);
	if (ns >= 10ull * NSEC_PER_SEC) {
		uint64_t all;
		absolutetime_to_nanoseconds(lv_fresh_abs, &all);
		if (lv_fresh_said != 0) {
			IOLog("SWEET SURF: gpu-written: %u made fresh in %llu ms\\n", lv_fresh_n, all / 1000000);
		}
		lv_fresh_said = t2;
		lv_fresh_n = 0;
		lv_fresh_abs = 0;
	}
}

IOReturn
IOSurfaceRootUserClient::trapLock(void *id, void *options, void *seedOut,
    void *, void *, void *)
{
	SweetSurface *s = sweet_surface_held(fLock, fRefs, (uint32_t)(uintptr_t)id);
	if (s == NULL) {
		return kIOReturnNotFound;
	}
	lv_surface_fresh(s, ((uintptr_t)options & kIOSurfaceLockReadOnly) != 0);       /* lavender: mk_gpuwinval.py */
''')

rg = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(rg, '''		smmu_surf = 2;          /* (mk_smmudefault.py: kernel-memory surfaces made black switcher cards, sxt3) */''',
      '''		smmu_surf = 3;          /* (mk_gpuwinval.py: the black cards of sxt3 fixed at lock time; 2 = copied by eagl) */''')
print('ok')
