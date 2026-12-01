"""lavender: an idle core no longer flushes its data cache before WFI (patch 1219; boot-arg lv_idle_flush=1: as before).

cpu_idle() calls platform_cache_idle_enter() before WFI on every platform without __ARM_COHERENT_IO__ (ours: the
SWEET board config, osfmk/arm/caches.c): FlushPoU_Dcache() - clean and invalidate the whole data cache by set/way -
each time a core goes idle. That is for cores whose caches lose power in idle; here idle is a plain WFI (clock
gating, wfi=1; no PSCI CPU_SUSPEND, the L2 SAW's SPM_CTL is 0): the caches keep their contents. Measured with
wfi=0 (no WFI at all, run wf0): App Library 52.5 fps vs ~40, the app switcher 44-47 vs 31-33 - the idle path, not
the work, held those scenes (every frame hands work between several threads and cores). Leaving the flush out
keeps the WFI (no power cost) without the flush's time and the cold cache after it.

usage: python mk_idleflush.py XNU_TREE   (after mk_memhog.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


c = f'{tree}/osfmk/arm64/cpu.c'
patch(c, '''TUNABLE(unsigned int, wfi, "wfi", 1);''', '''TUNABLE(unsigned int, wfi, "wfi", 1);
/* lavender (mk_idleflush.py): 1 = flush the data cache before WFI as before; 0 (default) = WFI keeps the caches */
TUNABLE(unsigned int, lv_idle_flush, "lv_idle_flush", 0);''')
patch(c, '''	if (wfi) {
#if !defined(APPLE_ARM64_ARCH_FAMILY)
		platform_cache_idle_enter();
#endif''', '''	if (wfi) {
#if !defined(APPLE_ARM64_ARCH_FAMILY)
		if (lv_idle_flush) {
			platform_cache_idle_enter();    /* lavender: mk_idleflush.py */
		}
#endif''')
print('ok')
