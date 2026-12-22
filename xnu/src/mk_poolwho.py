"""lavender DIAG: who holds the GPU pool (lv:pool). Test branches only.

lv:pool prints
- LV POOL: the bytes given out, by the caller of topaz_gpu_pool_alloc (its return address without the slide), and
  the free ranges (count, the largest);
- LV POOL SURF: the live surfaces with pool memory, by creator, size and format: how many, their bytes, how many are
  still published (an id lookup finds them), the sum of the retains of the others.

usage: python mk_poolwho.py XNU_TREE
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
    ('''static uint64_t pool_used, pool_peak;           /* lavender: bytes of the pool given out (mk_gpupoolstat.py) */
''', '''static uint64_t pool_used, pool_peak;           /* lavender: bytes of the pool given out (mk_gpupoolstat.py) */
/* lavender DIAG (mk_poolwho.py): each buffer given out, with the caller's return address */
#define POOL_WHO 2048
static struct { uint64_t pa, size; uintptr_t lr; } pool_who[POOL_WHO];
extern vm_offset_t vm_kernel_slide;
extern "C" void lv_pool_who(void);
void
lv_pool_who(void)
{
	struct { uintptr_t lr; uint64_t b; uint32_t n; } by[32];
	unsigned names = 0, n = 0, missed = 0;
	uint64_t all = 0, most = 0, freeb = 0;
	lck_mtx_lock(&gpu_pool_lock);
	for (unsigned i = 0; i < POOL_WHO; i++) {
		if (pool_who[i].pa == 0) {
			continue;
		}
		unsigned k;
		for (k = 0; k < names && by[k].lr != pool_who[i].lr; k++) {
		}
		if (k == names && names < 32) {
			by[k].lr = pool_who[i].lr;
			by[k].b = 0;
			by[k].n = 0;
			names++;
		}
		if (k < names) {
			by[k].b += pool_who[i].size;
			by[k].n++;
		} else {
			missed++;
		}
		all += pool_who[i].size;
		n++;
	}
	for (unsigned i = 0; i < pool_free_count; i++) {
		freeb += pool_free[i].size;
		most = pool_free[i].size > most ? pool_free[i].size : most;
	}
	const unsigned ranges = pool_free_count;
	const uint64_t used = pool_used;
	lck_mtx_unlock(&gpu_pool_lock);
	IOLog("LV POOL: %llu KB given out (%u buffers on the list, %llu KB); free %llu KB in %u ranges, the largest %llu KB\\n",
	    used >> 10, n, all >> 10, freeb >> 10, ranges, most >> 10);
	for (unsigned k = 0; k < names; k++) {
		IOLog("LV POOL: caller %#lx: %u buffers, %llu KB\\n", (unsigned long)(by[k].lr - vm_kernel_slide), by[k].n, by[k].b >> 10);
	}
	if (missed != 0) {
		IOLog("LV POOL: %u buffers of more callers\\n", missed);
	}
}
'''),
    ('''	lck_mtx_lock(&gpu_pool_lock);
	pool_used += size;                              /* lavender: mk_gpupoolstat.py */
''', '''	lck_mtx_lock(&gpu_pool_lock);
	for (unsigned i = 0; i < POOL_WHO; i++) {       /* lavender DIAG (mk_poolwho.py) */
		if (pool_who[i].pa == 0) {
			pool_who[i].pa = pa;
			pool_who[i].size = size;
			pool_who[i].lr = (uintptr_t)__builtin_return_address(0);
			break;
		}
	}
	pool_used += size;                              /* lavender: mk_gpupoolstat.py */
'''),
    ('''		range_free(pool_free, &pool_free_count, 2048, pa, size);
		pool_used = pool_used >= size ? pool_used - size : 0;      /* lavender: mk_gpupoolstat.py */
''', '''		range_free(pool_free, &pool_free_count, 2048, pa, size);
		for (unsigned i = 0; i < POOL_WHO; i++) {       /* lavender DIAG (mk_poolwho.py) */
			if (pool_who[i].pa == pa) {
				pool_who[i].pa = 0;
				break;
			}
		}
		pool_used = pool_used >= size ? pool_used - size : 0;      /* lavender: mk_gpupoolstat.py */
'''),
])

patch('iokit/Kernel/arm/SweetSurface.cpp', [
    ('''extern "C" void sweet_surface_report(void);
''', '''/* lavender DIAG (mk_poolwho.py): the live surfaces with GPU pool memory, by creator, size and format */
extern "C" void lv_pool_surfaces(void);
void
lv_pool_surfaces(void)
{
	static struct { char name[20]; uint32_t w, h, f, n, pub, refs; uint64_t b; } by[64];
	unsigned names = 0, n = 0, missed = 0;
	uint64_t all = 0;
	if (sweet_surface_lock == NULL) {
		return;
	}
	IOLockLock(sweet_surface_lock);
	for (SweetSurface *t = sweet_surface_all; t != NULL; t = t->allNext) {
		if (!t->gpuPool) {
			continue;
		}
		const char *who = t->creator[0] ? t->creator : "?";
		unsigned i;
		for (i = 0; i < names && !(by[i].w == t->width && by[i].h == t->height && by[i].f == t->pixelFormat &&
		    strncmp(by[i].name, who, sizeof(by[i].name)) == 0); i++) {
		}
		if (i == names && names < 64) {
			bzero(&by[i], sizeof(by[i]));
			strlcpy(by[i].name, who, sizeof(by[i].name));
			by[i].w = t->width;
			by[i].h = t->height;
			by[i].f = t->pixelFormat;
			names++;
		}
		n++;
		all += t->poolSize;
		if (i < names) {
			by[i].n++;
			by[i].b += t->poolSize;
			if (t->id < SWEET_SURFACE_MAX_ID && sweet_surface_table[t->id] == t) {
				by[i].pub++;
			} else {
				by[i].refs += (uint32_t)t->getRetainCount();
			}
		} else {
			missed++;
		}
	}
	IOLockUnlock(sweet_surface_lock);
	IOLog("LV POOL SURF: %u surfaces with pool memory, %llu KB\\n", n, all >> 10);
	for (unsigned i = 0; i < names; i++) {
		const uint32_t f = by[i].f;
		IOLog("LV POOL SURF: %s %ux%u '%c%c%c%c': %u, %llu KB, %u published, retains of the others %u\\n", by[i].name, by[i].w,
		    by[i].h, (char)(f >> 24) ? (char)(f >> 24) : '.', (char)(f >> 16) ? (char)(f >> 16) : '.',
		    (char)(f >> 8) ? (char)(f >> 8) : '.', (char)f ? (char)f : '.', by[i].n, by[i].b >> 10, by[i].pub, by[i].refs);
	}
	if (missed != 0) {
		IOLog("LV POOL SURF: %u more of other kinds\\n", missed);
	}
}

extern "C" void sweet_surface_report(void);
'''),
])

patch('bsd/dev/sweet_usb.c', [
    ('''	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
''', '''	} else if (strcmp(cmd, "lv:pool") == 0) {       /* lavender DIAG (mk_poolwho.py) */
		extern void lv_pool_who(void);
		extern void lv_pool_surfaces(void);
		lv_pool_who();
		lv_pool_surfaces();
	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
'''),
])
print('ok')
