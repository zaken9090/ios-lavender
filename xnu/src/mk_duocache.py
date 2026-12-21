"""lavender: Portrait reads the second camera's raw frame through a cached map (patch 1573).

The second camera's colour picture (648x486 from its raw frame, each Portrait frame) took 12 ms: the raw buffers are mapped
without the cache and each line was read from DRAM uncached; two threads did not make it quicker (the bus, not the cores). The
raw buffers are now mapped once more with the cache (as the VFE's frames are), the part read is cleaned from the cache first
(the camera wrote it by DMA) and then read at cached speed. lv_duo_cache=0: the uncached map as before.

usage: python mk_duocache.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''	if (lv_cam2_frame(&pa, &raw, &rw, &rh, &rs) == 0 || rw < 2 * DUO_W || rh < 2 * DUO_H) {
		return false;
	}
''', '''	if (lv_cam2_frame(&pa, &raw, &rw, &rh, &rs) == 0 || rw < 2 * DUO_W || rh < 2 * DUO_H) {
		return false;
	}
	/* lavender (mk_duocache.py): through a cached map of the same buffer, its lines cleaned first */
	static uint32_t cache = 1, parsed;
	static struct {
		uint64_t pa;
		const uint8_t *va;
	} dc[4];
	if (!parsed) {
		parsed = 1;
		(void)PE_parse_boot_argn("lv_duo_cache", &cache, sizeof(cache));
	}
	const uint32_t span = rs * 2 * DUO_H;
	for (unsigned i = 0; cache != 0 && i < 4; i++) {
		if (dc[i].pa == pa) {
			sweet_dcache_flush((vm_offset_t)dc[i].va, span);
			raw = dc[i].va;
			break;
		}
		if (dc[i].pa == 0) {
			IOMemoryDescriptor *md = IOMemoryDescriptor::withAddressRange(pa, round_page(span),
			    kIODirectionInOut | (kIOCopybackCache << kIOMemoryBufferCacheShift), TASK_NULL);
			IOMemoryMap *map = md != NULL ? md->map(kIOMapCopybackCache) : NULL;
			if (map != NULL) {
				dc[i].va = (const uint8_t *)map->getVirtualAddress();      /* (kept for good, with md) */
				dc[i].pa = pa;
				sweet_dcache_flush((vm_offset_t)dc[i].va, span);
				raw = dc[i].va;
			} else {
				OSSafeReleaseNULL(md);
			}
			break;
		}
	}
''')
open(p, 'w', newline='\n').write(s)
print('mk_duocache: ok')
