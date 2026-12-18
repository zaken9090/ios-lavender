"""lavender: the JPEG block's output read through a cacheable view.

The buffer the block writes the scan into (lv_jpeg_hw, mk_jpeghw.py) was read through the GPU pool's write-combined view:
copying ~450 KB of it took ~5 ms a frame with Live Photo's 30 pictures a second, the largest single item of the camera
preview's CPU time. Now the pool's cacheable view, its lines dropped after the block is done and before the first read.

usage: python mk_jpegcache.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


C = f'{tree}/bsd/dev/sweet_cam.c'
J = f'{tree}/iokit/Kernel/arm/LavenderJpeg.cpp'

patch(C, '''		uint64_t pa = topaz_gpu_pool_alloc(CJ_OUT, &va);
		if (pa != 0 && va != NULL && pa + CJ_OUT <= 0xC0000000ull) {''', '''		uint64_t pa = topaz_gpu_pool_alloc(CJ_OUT, &va);
		extern void *topaz_gpu_pool_cached(uint64_t pa);        /* lavender (mk_jpegcache.py): for the CPU's reads */
		void *cva = pa != 0 ? topaz_gpu_pool_cached(pa) : NULL;
		va = cva != NULL ? cva : va;
		if (pa != 0 && va != NULL && pa + CJ_OUT <= 0xC0000000ull) {''')

patch(J, '''	if (r == 0 && (hb[hn - 2] != 0xff || hb[hn - 1] != 0xd9)) {
		r = -5;
	}
	if (r == 0) {
		sweet_dcache_flush((vm_offset_t)hb, hn);        /* (the block wrote it) */
	}
''', '''	if (r == 0) {
		sweet_dcache_flush((vm_offset_t)hb, hn);        /* (the block wrote it; a cacheable view, mk_jpegcache.py) */
	}
	if (r == 0 && (hb[hn - 2] != 0xff || hb[hn - 1] != 0xd9)) {
		r = -5;
	}
''')
print("ok")
