"""lavender: M2S writes a GPU-pool destination through the pool's cacheable view (patch 1461).

The camera's Photo preview rotation (1504x1128 -> 1128x1504 '420f', 30 a second at the Photo pipeline's full rate)
took 18 ms of a Gold core in mediaserverd's priority-59 thread, of it ~4 ms the move itself (run jp1215m): the
source was flushed through its uncached mapping as well as through the pool's cacheable view (the CPU reads the
cacheable view only), and the result was built in a scratch buffer and copied into the destination's
write-combined mapping (2.5 MB). With the whole Photo pipeline at 30 frames a second the Gold cores were full and
backboardd's render thread (priority 54) got too little: the preview showed 3 frames a second.

Now (lv_m2s_fast=1, default): the source's uncached mapping is flushed only when its cacheable view is not used,
and a destination in the GPU pool is written in place through its cacheable view (invalidated first, cleaned
after), as the packed-P3 path (mk_m2sp420.py) does already.

usage: python mk_m2sfast.py XNU_TREE   (after mk_m2sp420.py)
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:80], s.count(old))
    s = s.replace(old, new)


sub('''		sweet_dcache_flush((vm_offset_t)s.va, s.s->allocSize);         /* whoever wrote it, the CPU reads memory */
		uint8_t *sb = m2s_scratch(0, s.s->allocSize), *db = m2s_scratch(1, d.s->allocSize);
		uint8_t *dva = d.va, *cva = NULL;
		if (pk != NULL && d.s->scanoutPhys != 0) {      /* (mk_m2sp420.py) the 8-bit picture written in place, cached */
			uint8_t *tv = (uint8_t *)topaz_gpu_pool_cached(d.s->scanoutPhys);
			if (tv != NULL) {
				dva = tv;
				db = tv;
			}
		}''', '''		static int fast = -1;                   /* (mk_m2sfast.py) */
		if (fast < 0) {
			fast = 1;
			PE_parse_boot_argn("lv_m2s_fast", &fast, sizeof(fast));
		}
		if (fast == 0) {
			sweet_dcache_flush((vm_offset_t)s.va, s.s->allocSize);  /* whoever wrote it, the CPU reads memory */
		}
		uint8_t *sb = m2s_scratch(0, s.s->allocSize), *db = m2s_scratch(1, d.s->allocSize);
		uint8_t *dva = d.va, *cva = NULL;
		bool din = false;                       /* (mk_m2sfast.py) the destination written in place, cached */
		if (pk != NULL && d.s->scanoutPhys != 0) {      /* (mk_m2sp420.py) the 8-bit picture written in place, cached */
			uint8_t *tv = (uint8_t *)topaz_gpu_pool_cached(d.s->scanoutPhys);
			if (tv != NULL) {
				dva = tv;
				db = tv;
			}
		} else if (fast != 0 && d.s->gpuPool && d.s->scanoutPhys != 0 && d.s->memory != NULL &&
		    d.s->memory->getLength() < (1ull << 31)) {
			uint8_t *tv = (uint8_t *)topaz_gpu_pool_cached(d.s->scanoutPhys);
			if (tv != NULL) {
				sweet_dcache_flush((vm_offset_t)tv, d.s->allocSize);    /* no stale lines over what is kept */
				dva = tv;
				db = tv;
				din = true;
			}
		}''')

sub('''			cva = (uint8_t *)topaz_gpu_pool_cached(s.s->scanoutPhys);    /* the GPU pool's cacheable view, invalidated */
			if (cva != NULL) {
				sweet_dcache_flush((vm_offset_t)cva, (unsigned)s.s->memory->getLength());
			}
		}''', '''			cva = (uint8_t *)topaz_gpu_pool_cached(s.s->scanoutPhys);    /* the GPU pool's cacheable view, invalidated */
			if (cva != NULL) {
				sweet_dcache_flush((vm_offset_t)cva, (unsigned)s.s->memory->getLength());
			}
		}
		if (fast != 0 && cva == NULL) {         /* (mk_m2sfast.py) read through this mapping: flushed */
			sweet_dcache_flush((vm_offset_t)s.va, s.s->allocSize);
		}''')

sub('''			if (dx != 0 || dy != 0 || dw != d.w || dh != d.h) {
				sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);''', '''			if (!din && (dx != 0 || dy != 0 || dw != d.w || dh != d.h)) {
				sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);''')

open(p, 'w', newline='\n').write(s)
print('mk_m2sfast: ok')
