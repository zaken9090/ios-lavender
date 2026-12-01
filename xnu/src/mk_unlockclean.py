"""lavender: what a task wrote into an IOSurface goes to memory when it unlocks it (patch 1225; boot-arg
lv_surf_wclean=0: as before).

Since xnu 1220 the GPU reads arena surfaces as they are (cached memory); xnu 1224 puts a new surface's zeroes
in memory at creation. A surface a CPU then draws into (app snapshots decoded for the app switcher, status-bar
text such as "searching") kept those pixels in that CPU's data cache, and the GPU read the zeroes: white
switcher cards, black boxes flashing on the lock screen (runs zfb, zf2, user 2026-12-02). As mk_gpuwinval.py
does for the other way (GPU wrote, a CPU reads, at lock), an unlock for writing now cleans the surface's
lines to memory (dc cvac over the kernel mapping), for kernel-memory surfaces (not the GPU pool's, not a
task's own memory) that the GPU has never drawn into: in those, a CPU's lines could be older than what the
GPU drew (a first try cleaned them all and AegirPoster crashed in a loop, run wc1). A line every 10 s:
  SWEET SURF: written: N cleaned at unlock in M ms

usage: python mk_unlockclean.py XNU_TREE   (after mk_zeroflush.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
s = open(p, newline='').read()
NL = '\\n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''IOReturn
IOSurfaceRootUserClient::trapUnlock(void *id, void *options, void *seedOut,
    void *, void *, void *)
{''', '''/* lavender (mk_unlockclean.py): a write unlock cleans the surface's lines to memory, for the GPU that reads it */
extern "C" void sweet_dcache_clean(vm_offset_t addr, unsigned length);  /* osfmk/arm/caches.c: dc cvac */
static uint32_t lv_wclean_on = 99, lv_wclean_n;
static uint64_t lv_wclean_abs, lv_wclean_said;

static void
lv_surface_written(SweetSurface *s)
{
	if (lv_wclean_on == 99) {
		lv_wclean_on = 1;
		(void)PE_parse_boot_argn("lv_surf_wclean", &lv_wclean_on, sizeof(lv_wclean_on));
	}
	if (!lv_wclean_on || s->gpuPool || s->wrapped || s->gpuWriter != 0) {
		return;
	}
	uintptr_t va = s->kernelAddress();
	uint64_t len = round_page_64(s->allocSize), t0 = mach_absolute_time(), t1, ns;
	if (va == 0 || len == 0 || len >= (1ull << 31)) {
		return;
	}
	sweet_dcache_clean((vm_offset_t)va, (unsigned)len);
	t1 = mach_absolute_time();
	lv_wclean_n++;
	lv_wclean_abs += t1 - t0;
	absolutetime_to_nanoseconds(t1 - lv_wclean_said, &ns);
	if (ns >= 10ull * NSEC_PER_SEC) {
		uint64_t all;
		absolutetime_to_nanoseconds(lv_wclean_abs, &all);
		if (lv_wclean_said != 0) {
			IOLog("SWEET SURF: written: %u cleaned at unlock in %llu ms''' + NL + '''", lv_wclean_n, all / 1000000);
		}
		lv_wclean_said = t1;
		lv_wclean_n = 0;
		lv_wclean_abs = 0;
	}
}

IOReturn
IOSurfaceRootUserClient::trapUnlock(void *id, void *options, void *seedOut,
    void *, void *, void *)
{''')
sub('''	IOReturn ret = sweet_surface_seed_out(s, seedOut,
	    !((uintptr_t)options & kIOSurfaceLockReadOnly));''', '''	if (!((uintptr_t)options & kIOSurfaceLockReadOnly)) {
		lv_surface_written(s);          /* lavender: mk_unlockclean.py */
	}
	IOReturn ret = sweet_surface_seed_out(s, seedOut,
	    !((uintptr_t)options & kIOSurfaceLockReadOnly));''')
open(p, 'w', newline='\n').write(s)
print('ok')
