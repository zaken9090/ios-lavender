"""lavender: 4:2:0 frames leave a part of the GPU pool free (lv_pool_keep_mb, default 24).

In Video and Slo-mo mediaserverd makes 28-41 capture frames of 3-4.5 MB each; all of them took pool memory until the
pool was full (267-272 of 277 MB). The scaler's ring of preview pictures comes from the same pool, after them when the
mode starts: without room there every transfer to the packed preview surface failed and the picture stood still.
A frame without pool memory only costs a copy (the ISP's output is copied into it instead of written in place), so
the frames now stop at lv_pool_keep_mb before the pool's end. The screen's own surfaces are not held back.

usage: python mk_poolkeep.py XNU_TREE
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


patch('iokit/Kernel/arm/TopazAdreno.cpp', [
    ('''static void pool_give_back(uint64_t pa, uint64_t size);
''', '''/* lavender (mk_poolkeep.py): bytes of the pool not given out */
extern "C" uint64_t topaz_gpu_pool_left(void);
uint64_t
topaz_gpu_pool_left(void)
{
	const uint64_t all = (uint64_t)(GPU_POOL_SIZE / GPU_POOL_CHUNK) * (GPU_POOL_CHUNK - GPU_POOL_UNIT);
	const uint64_t used = pool_used;
	return all > used ? all - used : 0;
}

static void pool_give_back(uint64_t pa, uint64_t size);
'''),
])

patch('iokit/Kernel/arm/SweetSurface.cpp', [
    ('''/*
 * With gpu=1 the screen-sized surfaces come from the GPU pool: contiguous, below 4 GiB,
''', '''/*
 * lavender (mk_poolkeep.py): 4:2:0 frames leave lv_pool_keep_mb of the pool free. The scaler's ring of preview
 * pictures must find room there (without it the preview stands still); a frame without pool memory costs a copy.
 */
extern "C" uint64_t topaz_gpu_pool_left(void);
static bool
lv_pool_kept(const SweetSurface *s, uint64_t take)
{
	static uint32_t keep = 24, parsed, told;
	if (!parsed) {
		parsed = 1;
		PE_parse_boot_argn("lv_pool_keep_mb", &keep, sizeof(keep));
	}
	if (s->pixelFormat != 0x34323066u && s->pixelFormat != 0x34323076u) {
		return false;
	}
	const uint64_t left = topaz_gpu_pool_left();
	if (left >= take + ((uint64_t)keep << 20)) {
		return false;
	}
	if (told++ < 4) {
		IOLog("SWEET SURF: a %ux%u 4:2:0 frame without pool memory: the %llu MB left there are kept\\n", s->width, s->height,
		    left >> 20);
	}
	return true;
}

/*
 * With gpu=1 the screen-sized surfaces come from the GPU pool: contiguous, below 4 GiB,
'''),
    ('''		uint64_t take = s->allocSize + 64ull * s->bytesPerRow;
		uint64_t pa = topaz_gpu_pool_alloc(take, &va);
''', '''		uint64_t take = s->allocSize + 64ull * s->bytesPerRow;
		uint64_t pa = lv_pool_kept(s, take) ? 0 : topaz_gpu_pool_alloc(take, &va);     /* (mk_poolkeep.py) */
'''),
])
print('ok')
