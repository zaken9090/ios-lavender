"""lavender: the telephoto picture reads the wide one through the pool's cached view (lv_tele_cached, default 1).

With lv_cam_tele=1 the telephoto's frame is the middle half of the wide camera's picture, enlarged twice. The wide
picture is a GPU pool surface, and the kernel's own mapping of pool memory is write-combined: every load from it goes
to the DRAM by itself, no cache line is kept, nothing is fetched ahead. Reading 0.8 MB that way was most of the 10-11 ms
the telephoto cost in every frame tick (Video: 21 + 11 ms of 33, frames skipped at the source).

The source rows are now read through the pool chunk's cacheable view (the one the scaler and the display's copy path
use), after the window's lines are dropped from the cache: the CPP wrote them into the DRAM behind it.

usage: python mk_telecache.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, subs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (rel, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''		y = &w->planes[0];
		c = &w->planes[1];
		const uint32_t x0 = (y->width / 4) & ~1u, y0 = (y->height / 4) & ~1u;
		const uint32_t g[8] = { y->bytesPerRow, c->bytesPerRow, (y->width / 2) & ~1u, (y->height / 2) & ~1u, dy->bytesPerRow,
			                dc->bytesPerRow, dy->width & ~15u, dy->height & ~1u };
''', '''		y = &w->planes[0];
		c = &w->planes[1];
		const uint32_t x0 = (y->width / 4) & ~1u, y0 = (y->height / 4) & ~1u;
		const uint32_t g[8] = { y->bytesPerRow, c->bytesPerRow, (y->width / 2) & ~1u, (y->height / 2) & ~1u, dy->bytesPerRow,
			                dc->bytesPerRow, dy->width & ~15u, dy->height & ~1u };
		{
			/*
			 * lavender (mk_telecache.py): the wide picture through the pool's cached view; the window's lines out of
			 * the cache first (the CPP wrote them behind it). The write-combined mapping gives every load its own trip
			 * to the DRAM.
			 */
			static int cached = -1;
			if (cached < 0) {
				cached = 1;
				PE_parse_boot_argn("lv_tele_cached", &cached, sizeof(cached));
			}
			const uint8_t *cv = cached != 0 && w->gpuPool && w->scanoutPhys != 0 && w->memory != NULL &&
			    w->memory->getLength() < (1ull << 31) ? (const uint8_t *)topaz_gpu_pool_cached(w->scanoutPhys) : NULL;
			if (cv != NULL) {
				sweet_dcache_flush((vm_offset_t)(cv + y->offset + (uint64_t)y0 * y->bytesPerRow), g[3] * y->bytesPerRow);
				sweet_dcache_flush((vm_offset_t)(cv + c->offset + (uint64_t)(y0 / 2) * c->bytesPerRow),
				    (g[3] / 2 + 1) * c->bytesPerRow);
				sv = cv;
			}
		}
'''),
])
print('ok')
