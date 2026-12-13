r"""lavender: the GPU pool never hands out memory past its chunks, and a range freed twice is refused (patch 1419).

The hard hangs during camera captures (runs ph1213zo, zr, zv; no panic, the guards silent) all had one line
before them: "IOMemoryDescriptor physical with managed page 0xa9000000:0x4000000" from topaz_gpu_pool_alloc -
a third 64 MB pool chunk mapped at 0xA9000000, past the pool's 128 MB, over RAM iOS's VM owns (from 0xAA000000).
Only a broken free list gets there: range_free never checked for overlaps, so a range freed twice became a
second entry, and a later neighbour merged both into one range reaching past the chunk end (by the size of the
twice-freed range). Allocations from it then overlapped other buffers and finally iOS's pages.

Now range_free refuses a range that overlaps a free one (a line with the caller, at most 16), and
topaz_gpu_pool_alloc refuses (and leaks, with a line) a range that does not lie inside one chunk of the pool.

usage: python mk_poolguard.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old[:60])
    s = s.replace(old, new)


sub('''	for (at = 0; at < *count && f[at].start < address; at++) {
	}
	if (at > 0 && f[at - 1].start + f[at - 1].size == address) {''', '''	for (at = 0; at < *count && f[at].start < address; at++) {
	}
	/* lavender (mk_poolguard.py): a range that overlaps a free one is freed twice: refused, not merged */
	if ((at > 0 && f[at - 1].start + f[at - 1].size > address) || (at < *count && address + size > f[at].start)) {
		static uint32_t told;
		if (told++ < 16) {
			IOLog("LVGPU pool: free of %#llx+%#llx overlaps a free range (freed twice?), refused; from %p %p\\n",
			    address, size, __builtin_return_address(0), __builtin_return_address(1));
		}
		return;
	}
	if (at > 0 && f[at - 1].start + f[at - 1].size == address) {''')

sub('''	pa = range_alloc(pool_free, &pool_free_count, size);
	if (pa == 0) {
		return 0;
	}
	unsigned c = (unsigned)((pa - GPU_POOL_BASE) / GPU_POOL_CHUNK);
	if (gpu_chunk_va[c] == NULL) {''', '''	pa = range_alloc(pool_free, &pool_free_count, size);
	if (pa == 0) {
		return 0;
	}
	unsigned c = (unsigned)((pa - GPU_POOL_BASE) / GPU_POOL_CHUNK);
	/* lavender (mk_poolguard.py): inside one chunk of the pool, or not at all (past it is iOS's RAM) */
	if (pa < GPU_POOL_BASE || c >= GPU_POOL_SIZE / GPU_POOL_CHUNK ||
	    pa + size > GPU_POOL_BASE + (uint64_t)c * GPU_POOL_CHUNK + GPU_POOL_CHUNK - GPU_POOL_UNIT) {
		static uint32_t told;
		if (told++ < 16) {
			IOLog("LVGPU pool: %#llx+%#llx from the free list is not inside a pool chunk: left out\\n", pa, size);
		}
		return 0;
	}
	if (gpu_chunk_va[c] == NULL) {''')
open(path, 'w', newline='').write(s)
print('ok')
