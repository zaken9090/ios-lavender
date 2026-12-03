"""lavender: USB commands for the energy model's measurements - "lv:burn FIRST COUNT MS" and "lv:silver L" (patch 1252).

The scheduler's energy model needs, for each core type and clock step, how much work a core does per second and how
much current it draws. The stock device tree gives only relative "efficiency" (Silver 1024, Gold 1638), no power
table.

lv:burn FIRST COUNT MS: one kernel thread bound to each CPU FIRST .. FIRST+COUNT-1 (0-3 Gold, 4-7 Silver in the mixed
build) runs a fixed integer workload (xorshift + dependent loads / stores in a 4 KiB table) for MS milliseconds
(100-60000) at default priority and prints "LV BURN cpu N: I k iterations in T ms (R per us)". The battery current is
in the LVM line every second (sweetchg=0: the phone runs from the battery).
lv:silver L: the Silver cluster's PLL to L (58..96, x 19.2 MHz) now, as lv_silver_l does at boot; the rail stays at
the 872 mV S1 has. lv:gold L (existing) pins the Gold governor at a step with its voltage.
Mixed build only.

usage: python mk_burn.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(S, '''STARTUP(THREAD_CALL, STARTUP_RANK_LAST, lvm_startup);

#endif /* __ARM_16K_PG__ */
''', '''STARTUP(THREAD_CALL, STARTUP_RANK_LAST, lvm_startup);

#if defined(TOPAZ_MIXED)
/* lavender (mk_burn.py): lv:burn FIRST COUNT MS - a fixed workload on each CPU, for the energy model */
static uint32_t lvb_tab[MAX_CPUS][1024] __attribute__((aligned(64)));

static void
lvb_thread(void *arg, __unused wait_result_t wr)
{
	uint32_t cpu = (uint32_t)((uintptr_t)arg & 0xff), ms = (uint32_t)((uintptr_t)arg >> 8);
	processor_t pr = processor_array[cpu];
	uint64_t x = 0x9E3779B97F4A7C15ull ^ ((uint64_t)cpu << 32), acc = 0, it = 0, start, end, now, dl;

	thread_bind(pr);
	thread_block(THREAD_CONTINUE_NULL);
	nanoseconds_to_absolutetime((uint64_t)ms * NSEC_PER_MSEC, &dl);
	start = mach_absolute_time();
	end = start + dl;
	uint32_t *t = lvb_tab[cpu];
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
	uint64_t ns;
	absolutetime_to_nanoseconds(now - start, &ns);
	printf("LV BURN cpu %u (on %d): %llu k iterations in %llu ms (%llu per us) [%llx]\\n", cpu, cpu_number(), it / 1000,
	    ns / NSEC_PER_MSEC, ns != 0 ? it * 1000 / ns : 0, acc & 0xff);
	thread_bind(PROCESSOR_NULL);
}

void lv_burn(uint32_t first, uint32_t count, uint32_t ms);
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
			printf("LV BURN: cpu %u not started\\n", c);
			continue;
		}
		thread_deallocate(th);
	}
}
#endif /* TOPAZ_MIXED */

#endif /* __ARM_16K_PG__ */
''')

M = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(M, '''#endif
static void
silver_set(uint32_t l)
{
''', '''#endif
static void silver_set(uint32_t l);

/* lavender (mk_burn.py): lv:silver L */
extern "C" int lv_silver_set_l(uint32_t l);
extern "C" int
lv_silver_set_l(uint32_t l)
{
	if (ml_get_cpu_count() <= 4 || l < 58 || l > 96) {
		return -1;
	}
	silver_set(l);
	return 0;
}

static void
silver_set(uint32_t l)
{
''')

U = f'{tree}/bsd/dev/sweet_usb.c'
patch(U, '''extern int lv_gold_set_l(uint32_t l);          /* LavenderMetrics.cpp (xnu/src/mk_goldclock.py) */
''', '''extern int lv_gold_set_l(uint32_t l);          /* LavenderMetrics.cpp (xnu/src/mk_goldclock.py) */
#if defined(TOPAZ_MIXED)
extern int lv_silver_set_l(uint32_t l);        /* (mk_burn.py) */
extern void lv_burn(uint32_t first, uint32_t count, uint32_t ms);
#endif
''')
patch(U, '''	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
		ud_hold(cmd + 8);
''', '''#if defined(TOPAZ_MIXED)
	} else if (strncmp(cmd, "lv:burn ", 8) == 0) {
		int v[3] = { 0, 0, 0 };         /* lavender (mk_burn.py) */
		if (ud_numbers(cmd + 8, v, 3) != 3) {
			printf("LV USB: lv:burn FIRST COUNT MS\\n");
		} else {
			lv_burn((uint32_t)v[0], (uint32_t)v[1], (uint32_t)v[2]);
		}
	} else if (strncmp(cmd, "lv:silver ", 10) == 0) {
		int l = 0;
		if (ud_numbers(cmd + 10, &l, 1) != 1 || lv_silver_set_l((uint32_t)l) != 0) {
			printf("LV USB: bad lv:silver (L 58..96, Silver in use)\\n");
		}
#endif
	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
		ud_hold(cmd + 8);
''')
print('ok')
