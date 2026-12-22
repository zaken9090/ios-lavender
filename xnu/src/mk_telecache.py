"""lavender: the telephoto picture reads the wide one through the pool's cached view (lv_tele_cached, default 1).

With lv_cam_tele=1 the telephoto's frame is the middle half of the wide camera's picture, enlarged twice. The wide
picture is a GPU pool surface, and the kernel's own mapping of pool memory is write-combined: every load from it goes
to the DRAM by itself, no cache line is kept, nothing is fetched ahead. Reading 0.8 MB that way was most of the 10-11 ms
the telephoto cost in every frame tick (Video: 21 + 11 ms of 33, frames skipped at the source).

The source rows are now read through the pool chunk's cacheable view (the one the scaler and the display's copy path
use), after the window's lines are dropped from the cache: the CPP wrote them into the DRAM behind it. The depth
feed (Portrait), which shrinks the same middle half, reads the same way.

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
    ('''/* both views of this tick, for the thread when it is free: main: the whole picture of the main camera */
''', '''/*
 * lavender (mk_telecache.py): bytes [off, off + len) of a pool surface for reading: the pool's cacheable view, those
 * lines dropped from the cache first (the CPP wrote them into the DRAM behind it). NULL: not a pool surface, or
 * lv_tele_cached=0. The surface's own kernel mapping is write-combined: every load from it goes to the DRAM by itself.
 */
static const uint8_t *
isp_pool_read(SweetSurface *s, uint64_t off, uint64_t len)
{
	static int cached = -1;
	if (cached < 0) {
		cached = 1;
		PE_parse_boot_argn("lv_tele_cached", &cached, sizeof(cached));
	}
	if (cached == 0 || s == NULL || !s->gpuPool || s->scanoutPhys == 0 || s->memory == NULL ||
	    s->memory->getLength() >= (1ull << 31) || off + len > s->memory->getLength()) {
		return NULL;
	}
	const uint8_t *cv = (const uint8_t *)topaz_gpu_pool_cached(s->scanoutPhys);
	if (cv != NULL) {
		sweet_dcache_flush((vm_offset_t)(cv + off), (unsigned)len);
	}
	return cv;
}

/* both views of this tick, for the thread when it is free: main: the whole picture of the main camera */
'''),
    ('''	const struct sweet_surface_plane *y = &main->planes[0];
	s_dep.busy = 1;
''', '''	const struct sweet_surface_plane *y = &main->planes[0];
	{                                       /* (mk_telecache.py) the middle half's rows through the cached view */
		const uint8_t *cv = isp_pool_read(main, y->offset + (uint64_t)(y->height / 4) * y->bytesPerRow,
		    (uint64_t)(y->height / 2) * y->bytesPerRow);
		v = cv != NULL ? cv : v;
	}
	s_dep.busy = 1;
'''),
    ('''		const uint32_t g[8] = { y->bytesPerRow, c->bytesPerRow, (y->width / 2) & ~1u, (y->height / 2) & ~1u, dy->bytesPerRow,
			                dc->bytesPerRow, dy->width & ~15u, dy->height & ~1u };
		if (isp_fit(sv + y->offset''', '''		const uint32_t g[8] = { y->bytesPerRow, c->bytesPerRow, (y->width / 2) & ~1u, (y->height / 2) & ~1u, dy->bytesPerRow,
			                dc->bytesPerRow, dy->width & ~15u, dy->height & ~1u };
		{                               /* (mk_telecache.py) the window's rows of both planes through the cached view */
			const uint64_t from = y->offset + (uint64_t)y0 * y->bytesPerRow;
			const uint64_t to = c->offset + (uint64_t)(y0 / 2 + g[3] / 2 + 1) * c->bytesPerRow;
			const uint8_t *cv = to > from ? isp_pool_read(w, from, MIN(to, (uint64_t)w->allocSize) - from) : NULL;
			sv = cv != NULL ? cv : sv;
		}
		if (isp_fit(sv + y->offset'''),
])
print('ok')
