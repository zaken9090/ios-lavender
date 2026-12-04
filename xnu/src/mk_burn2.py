"""lavender: lv:burn takes a workload MODE (patch 1253): "lv:burn FIRST COUNT MS [MODE]".

Run em1 (1252): the first workload is one chain of dependent operations (xorshift feeding a load / store in a 4 KiB
table), latency-bound: the A73 and the A53 do the same work per clock (119 / 120 iterations a us at 1113 MHz), which
says nothing about how much faster Gold runs real code. Two more:
  MODE 1  four independent xorshift streams with a multiply each, no memory: instruction-level parallelism (the A73's
          out-of-order core against the A53's in-order dual issue);
  MODE 2  a dependent pointer walk over 512 KiB (beyond L1, in Gold's 1 MiB / Silver's 512 KiB L2 and DDR): memory
          latency.
MODE 0 stays the first workload. The line gets "mode N".

usage: python mk_burn2.py XNU_TREE   (after mk_burn.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(S, '''static uint32_t lvb_tab[MAX_CPUS][1024] __attribute__((aligned(64)));
''', '''static uint32_t lvb_tab[MAX_CPUS][1024] __attribute__((aligned(64)));
#define LVB_WALK        (512 * 1024 / 8)        /* (mk_burn2.py) entries of the mode 2 walk, per CPU */
static uint64_t *lvb_walk[MAX_CPUS];
''')
patch(S, '''	uint32_t cpu = (uint32_t)((uintptr_t)arg & 0xff), ms = (uint32_t)((uintptr_t)arg >> 8);
''', '''	uint32_t cpu = (uint32_t)((uintptr_t)arg & 0xff), mode = (uint32_t)(((uintptr_t)arg >> 8) & 0xf),
	    ms = (uint32_t)((uintptr_t)arg >> 12);
''')
patch(S, '''	uint32_t *t = lvb_tab[cpu];
	do {
		for (int i = 0; i < 4096; i++) {
			x ^= x << 13;
			x ^= x >> 7;
			x ^= x << 17;
			uint32_t *e = &t[(x ^ acc) & 1023];
			acc += *e;
			*e = (uint32_t)(acc ^ x);
		}
		it += 4096;
		now = mach_absolute_time();
	} while (now < end);
''', '''	uint32_t *t = lvb_tab[cpu];
	uint64_t y = x * 3, z = x * 5, w = x * 7, p = 0;
	uint64_t *walk = lvb_walk[cpu];
	do {
		if (mode == 1) {
			/* (mk_burn2.py) four independent streams */
			for (int i = 0; i < 4096; i++) {
				x ^= x << 13; x ^= x >> 7; x ^= x << 17;
				y ^= y << 13; y ^= y >> 7; y ^= y << 17;
				z ^= z << 13; z ^= z >> 7; z ^= z << 17;
				w ^= w << 13; w ^= w >> 7; w ^= w << 17;
				acc += (x * 0x9E3779B1u) ^ (y * 0x85EBCA77u) ^ (z * 0xC2B2AE3Du) ^ (w * 0x27D4EB2Fu);
			}
		} else if (mode == 2 && walk != NULL) {
			/* (mk_burn2.py) a dependent walk over 512 KiB */
			for (int i = 0; i < 4096; i++) {
				p = walk[p];
			}
			acc += p;
		} else {
			for (int i = 0; i < 4096; i++) {
				x ^= x << 13;
				x ^= x >> 7;
				x ^= x << 17;
				uint32_t *e = &t[(x ^ acc) & 1023];
				acc += *e;
				*e = (uint32_t)(acc ^ x);
			}
		}
		it += 4096;
		now = mach_absolute_time();
	} while (now < end);
''')
patch(S, '''	printf("LV BURN cpu %u (on %d): %llu k iterations in %llu ms (%llu per us) [%llx]\\n", cpu, cpu_number(), it / 1000,
	    ns / NSEC_PER_MSEC, ns != 0 ? it * 1000 / ns : 0, acc & 0xff);
''', '''	printf("LV BURN cpu %u (on %d): %llu k iterations in %llu ms (%llu per us) [%llx] mode %u\\n", cpu, cpu_number(),
	    it / 1000, ns / NSEC_PER_MSEC, ns != 0 ? it * 1000 / ns : 0, acc & 0xff, mode);
''')
patch(S, '''void lv_burn(uint32_t first, uint32_t count, uint32_t ms);
void
lv_burn(uint32_t first, uint32_t count, uint32_t ms)
{
	if (ms < 100 || ms > 60000 || first >= MAX_CPUS || count == 0 || first + count > MAX_CPUS) {
		printf("LV BURN: lv:burn FIRST COUNT MS (MS 100-60000)\\n");
		return;
	}
	for (uint32_t c = first; c < first + count; c++) {
		thread_t th;
		if (processor_array[c] == PROCESSOR_NULL ||
		    kernel_thread_start_priority(lvb_thread, (void *)(uintptr_t)(c | ((uintptr_t)ms << 8)), BASEPRI_DEFAULT, &th) !=
		    KERN_SUCCESS) {
''', '''void lv_burn(uint32_t first, uint32_t count, uint32_t ms, uint32_t mode);
void
lv_burn(uint32_t first, uint32_t count, uint32_t ms, uint32_t mode)
{
	if (ms < 100 || ms > 60000 || first >= MAX_CPUS || count == 0 || first + count > MAX_CPUS || mode > 2) {
		printf("LV BURN: lv:burn FIRST COUNT MS [MODE 0-2] (MS 100-60000)\\n");
		return;
	}
	for (uint32_t c = first; c < first + count; c++) {
		thread_t th;
		if (mode == 2 && lvb_walk[c] == NULL) {
			/* (mk_burn2.py) a random cycle over the table: each entry the index of the next */
			uint64_t *wk = kalloc_data(LVB_WALK * sizeof(uint64_t), Z_WAITOK);
			if (wk == NULL) {
				printf("LV BURN: no memory for the walk\\n");
				return;
			}
			for (uint64_t i = 0; i < LVB_WALK; i++) {
				wk[i] = i;
			}
			uint64_t r = 0x2545F4914F6CDD1Dull ^ c;
			for (uint64_t i = LVB_WALK - 1; i > 0; i--) {       /* Sattolo: one cycle through every entry */
				r ^= r << 13; r ^= r >> 7; r ^= r << 17;
				uint64_t j = r % i, v = wk[i];
				wk[i] = wk[j];
				wk[j] = v;
			}
			lvb_walk[c] = wk;
		}
		if (processor_array[c] == PROCESSOR_NULL ||
		    kernel_thread_start_priority(lvb_thread, (void *)(uintptr_t)(c | ((uintptr_t)mode << 8) | ((uintptr_t)ms << 12)),
		    BASEPRI_DEFAULT, &th) != KERN_SUCCESS) {
''')

U = f'{tree}/bsd/dev/sweet_usb.c'
patch(U, '''extern void lv_burn(uint32_t first, uint32_t count, uint32_t ms);
''', '''extern void lv_burn(uint32_t first, uint32_t count, uint32_t ms, uint32_t mode);
''')
patch(U, '''		int v[3] = { 0, 0, 0 };         /* lavender (mk_burn.py) */
		if (ud_numbers(cmd + 8, v, 3) != 3) {
			printf("LV USB: lv:burn FIRST COUNT MS\\n");
		} else {
			lv_burn((uint32_t)v[0], (uint32_t)v[1], (uint32_t)v[2]);
		}
''', '''		int v[4] = { 0, 0, 0, 0 };      /* lavender (mk_burn.py, mk_burn2.py: MODE) */
		if (ud_numbers(cmd + 8, v, 4) < 3) {
			printf("LV USB: lv:burn FIRST COUNT MS [MODE]\\n");
		} else {
			lv_burn((uint32_t)v[0], (uint32_t)v[1], (uint32_t)v[2], (uint32_t)v[3]);
		}
''')
print('ok')
