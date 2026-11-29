"""lavender: how much of the 1 GB GPU pool is used - on the LVM line (patch 1188, RAM).

The GPU pool (TopazAdreno GPU_POOL_BASE 0xa1000000 + 1 GB, 64 MB chunks mapped on first use) holds the
GPU's physically contiguous buffers (identity SMMU). iOS's own RAM starts above it (0xe2000000, 2.44 GB
since 2026-11-29); if the pool is much bigger than it ever needs, it can shrink and iOS can have more.
The LVM line now ends with "| pool U/P MB c N": U in use now, P the peak since boot, N chunks mapped.

usage: python mk_gpupoolstat.py XNU_TREE   (after mk_gpuhbb.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


adr = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
patch(adr, '''static struct { uint64_t start, size; } pool_free[2048];
static unsigned pool_free_count;
''', '''static struct { uint64_t start, size; } pool_free[2048];
static unsigned pool_free_count;
static uint64_t pool_used, pool_peak;           /* lavender: bytes of the pool given out (mk_gpupoolstat.py) */

extern "C" void topaz_gpu_pool_stat(uint32_t *used_mb, uint32_t *peak_mb, uint32_t *chunks);
void
topaz_gpu_pool_stat(uint32_t *used_mb, uint32_t *peak_mb, uint32_t *chunks)
{
	uint32_t n = 0;
	for (unsigned c = 0; c < GPU_POOL_CHUNKS; c++) {
		n += gpu_chunk_va[c] != NULL;
	}
	*used_mb = (uint32_t)(pool_used >> 20);
	*peak_mb = (uint32_t)(pool_peak >> 20);
	*chunks = n;
}
''')
patch(adr, '''	if (va != NULL) {
		*va = gpu_chunk_va[c] + (pa - GPU_POOL_BASE - c * GPU_POOL_CHUNK);
	}
	return pa;
}''', '''	if (va != NULL) {
		*va = gpu_chunk_va[c] + (pa - GPU_POOL_BASE - c * GPU_POOL_CHUNK);
	}
	pool_used += size;                              /* lavender: mk_gpupoolstat.py */
	pool_peak = pool_used > pool_peak ? pool_used : pool_peak;
	return pa;
}''')
patch(adr, '''	if (pa >= GPU_POOL_BASE && pa + size <= GPU_POOL_BASE + GPU_POOL_SIZE) {
		range_free(pool_free, &pool_free_count, 2048, pa, size);
	}
}''', '''	if (pa >= GPU_POOL_BASE && pa + size <= GPU_POOL_BASE + GPU_POOL_SIZE) {
		range_free(pool_free, &pool_free_count, 2048, pa, size);
		pool_used = pool_used >= size ? pool_used - size : 0;      /* lavender: mk_gpupoolstat.py */
	}
}''')
lm = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(lm, '''extern "C" void redwood_gpu_watchdog(void);     /* RedwoodGPU.cpp (mk_gpuwatchdog.py) */
''', '''extern "C" void redwood_gpu_watchdog(void);     /* RedwoodGPU.cpp (mk_gpuwatchdog.py) */
extern "C" void topaz_gpu_pool_stat(uint32_t *used_mb, uint32_t *peak_mb, uint32_t *chunks);    /* mk_gpupoolstat.py */
''')
patch(lm, '''			n += snprintf(line + n, sizeof(line) - n, " | bat -");
		}
		if (ns != 0 && !quiet) {''', '''			n += snprintf(line + n, sizeof(line) - n, " | bat -");
		}
		{
			/* lavender (mk_gpupoolstat.py): at the end, so that tools/metrics.py reads the rest as before */
			uint32_t pu = 0, pp = 0, pc = 0;
			topaz_gpu_pool_stat(&pu, &pp, &pc);
			n += snprintf(line + n, sizeof(line) - n, " | pool %u/%u MB c %u", pu, pp, pc);
		}
		if (ns != 0 && !quiet) {''')
print('ok')
