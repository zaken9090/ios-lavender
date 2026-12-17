"""lavender: a lock for the GPU pool's free list (patch 1480).

topaz_gpu_pool_alloc() / _free() worked on the free list without one, and surfaces are made and freed by several
processes at once (a camera mode change: mediaserverd, Camera, backboardd, the display). Two of them could get the same
memory: run pi12171 has a camera picture in the middle of a screenshot's buffer. The list itself got damaged too:
"free of ... overlaps a free range (freed twice?)" and "from the free list is not inside a pool chunk" in 221 of 1919
saved logs; mk_poolguard.py (patch 1419) refused such ranges but did not find why they were there.

Now a mutex around the list and the counters. The chunks' mappings, made on first use, are published whole: the
descriptor before the address, and a second thread's mapping of the same chunk is dropped.

usage: python mk_poollock.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/TopazAdreno.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''#include <kern/thread.h>
''', '''#include <kern/thread.h>
#include <kern/locks.h>                 /* lavender (mk_poollock.py) */
''')
sub('''static bool gpu_pool_ready;
''', '''LCK_GRP_DECLARE(gpu_pool_grp, "lavender_gpu_pool");      /* lavender (mk_poollock.py): pool_free, pool_used */
LCK_MTX_DECLARE(gpu_pool_lock, &gpu_pool_grp);
static bool gpu_pool_ready;
''')
sub('''	if (!gpu_pool_ready) {
		/* one range per chunk''', '''	lck_mtx_lock(&gpu_pool_lock);           /* lavender (mk_poollock.py) */
	if (!gpu_pool_ready) {
		/* one range per chunk''')
sub('''	pa = range_alloc(pool_free, &pool_free_count, size);
	if (pa == 0) {
		return 0;
	}
''', '''	pa = range_alloc(pool_free, &pool_free_count, size);
	lck_mtx_unlock(&gpu_pool_lock);
	if (pa == 0) {
		return 0;
	}
''')
sub('''		IOMemoryMap *map = md != NULL ? md->map(kIOMapWriteCombineCache) : NULL;
		if (map != NULL) {
			gpu_chunk_va[c] = (uint8_t *)map->getVirtualAddress();     /* (kept for good, with md) */
			gpu_chunk_md[c] = md;
		}
		if (gpu_chunk_va[c] == NULL) {
			OSSafeReleaseNULL(map);
			OSSafeReleaseNULL(md);
			range_free(pool_free, &pool_free_count, 2048, pa, size);
			return 0;
		}
''', '''		IOMemoryMap *map = md != NULL ? md->map(kIOMapWriteCombineCache) : NULL;
		lck_mtx_lock(&gpu_pool_lock);   /* lavender (mk_poollock.py): the first mapping of the chunk stays */
		if (gpu_chunk_va[c] == NULL && map != NULL && map->getVirtualAddress() != 0) {
			gpu_chunk_md[c] = md;
			OSMemoryBarrier();
			gpu_chunk_va[c] = (uint8_t *)map->getVirtualAddress();     /* (kept for good, with md) */
			map = NULL;
			md = NULL;
		}
		const bool none = gpu_chunk_va[c] == NULL;
		if (none) {
			range_free(pool_free, &pool_free_count, 2048, pa, size);
		}
		lck_mtx_unlock(&gpu_pool_lock);
		OSSafeReleaseNULL(map);
		OSSafeReleaseNULL(md);
		if (none) {
			return 0;
		}
''')
sub('''	pool_used += size;                              /* lavender: mk_gpupoolstat.py */
	pool_peak = pool_used > pool_peak ? pool_used : pool_peak;
	return pa;
''', '''	lck_mtx_lock(&gpu_pool_lock);
	pool_used += size;                              /* lavender: mk_gpupoolstat.py */
	pool_peak = pool_used > pool_peak ? pool_used : pool_peak;
	lck_mtx_unlock(&gpu_pool_lock);
	return pa;
''')
sub('''		range_free(pool_free, &pool_free_count, 2048, pa, size);
		pool_used = pool_used >= size ? pool_used - size : 0;      /* lavender: mk_gpupoolstat.py */
''', '''		lck_mtx_lock(&gpu_pool_lock);   /* lavender (mk_poollock.py) */
		range_free(pool_free, &pool_free_count, 2048, pa, size);
		pool_used = pool_used >= size ? pool_used - size : 0;      /* lavender: mk_gpupoolstat.py */
		lck_mtx_unlock(&gpu_pool_lock);
''')
sub('''		if (map == NULL) {
			OSSafeReleaseNULL(md);
			return NULL;
		}
		gpu_chunk_cva[c] = (uint8_t *)map->getVirtualAddress();     /* (kept for good, with md) */
''', '''		if (map == NULL) {
			OSSafeReleaseNULL(md);
			return NULL;
		}
		if (!OSCompareAndSwapPtr(NULL, (void *)map->getVirtualAddress(), (void * volatile *)&gpu_chunk_cva[c])) {
			OSSafeReleaseNULL(map);         /* lavender (mk_poollock.py): another thread was first */
			OSSafeReleaseNULL(md);
			return gpu_chunk_cva[c] + (pa - GPU_POOL_BASE - c * GPU_POOL_CHUNK);
		}
''')
open(p, 'w', newline='\n').write(s)
print('mk_poollock: ok')
