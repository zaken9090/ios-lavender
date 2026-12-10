r"""lavender: a small processor and memory benchmark in the kernel (patch 1374).

Web pages are bound by one thread (2026-12-11: the speed-test page's main thread, 60 % of it style resolution
and malloc - a flat profile). Whether the processor side itself runs at the level of the hardware (DRAM and bus
clocks, caches, prefetch) was never measured. This is the measurement, the same loops as
tools/android-capture's bench (to be run under Android on the same phone):

  lv_bench=S   S seconds after boot a thread runs, bound to each processor in turn (all of them, or the ones in
               the mask lv_bench_cpus): a dependent integer chain (ns a step: the clock), pointer chases over
               32 KB / 512 KB / 64 MB (ns a step: L1, L2, DRAM latency), memcpy / memset / a read of 64 MB
               (MB/s: DRAM bandwidth). Each the best of three. Lines "LVBENCH cpu N midr ...".

Default off. The kernel's memory is mapped by large blocks: the chase has almost no TLB part (a user process
under Android with 4 KB pages does - compare with that in mind).

usage: python mk_bench.py XNU_TREE   (after mk_profbusy.py)
"""
import sys

tree = sys.argv[1]
NL = chr(92) + 'n'
p = f'{tree}/osfmk/kern/exception.c'
s = open(p, newline='').read()
assert 'lv_bench_start' not in s
s += '''
/*
 * lavender: lv_bench=S, a processor and memory benchmark on every processor (xnu/src/mk_bench.py)
 */
#include <kern/processor.h>
#include <kern/sched_prim.h>
#include <vm/vm_kern.h>
#include <pexpert/pexpert.h>

void lv_bench_start(void);

#define LVB_BIG (64u << 20)

static uint64_t
lvb_ns(uint64_t t0)
{
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	return ns;
}

/* a random cycle through n 4-byte cells (Sattolo), then `steps` steps along it: ps a step */
static uint64_t
lvb_chase(uint32_t *cell, uint32_t n, uint32_t steps)
{
	uint64_t x = 88172645463325252ull, best = ~0ull;
	for (uint32_t i = 0; i < n; i++) {
		cell[i] = i;
	}
	for (uint32_t i = n - 1; i > 0; i--) {
		x ^= x << 13; x ^= x >> 7; x ^= x << 17;
		uint32_t j = (uint32_t)(x % i), t = cell[i];
		cell[i] = cell[j];
		cell[j] = t;
	}
	for (int r = 0; r < 3; r++) {
		volatile uint32_t at = 0;
		uint32_t a = 0;
		uint64_t t0 = mach_absolute_time();
		for (uint32_t k = 0; k < steps; k++) {
			a = cell[a];
		}
		uint64_t ns = lvb_ns(t0);
		at = a;
		(void)at;
		if (ns < best) {
			best = ns;
		}
	}
	return best * 1000 / steps;
}

static void
lvb_one(int cpu, uint8_t *a, uint8_t *b)
{
	uint64_t best, t0, ns, midr = __builtin_arm_rsr64("MIDR_EL1");
	uint64_t ps_int, ps_l1, ps_l2, ps_ram, mb_copy, mb_set, mb_read;
	volatile uint64_t sink;
	uint64_t x = 1;

	/* warm up: the governor's clock */
	t0 = mach_absolute_time();
	while (lvb_ns(t0) < 400000000ull) {
		x = x * 6364136223846793005ull + 1442695040888963407ull;
	}
	best = ~0ull;
	for (int r = 0; r < 3; r++) {
		t0 = mach_absolute_time();
		for (uint32_t k = 0; k < 50000000u; k++) {
			x = x * 6364136223846793005ull + 1442695040888963407ull;    /* (a multiply and an add, each needing the last) */
		}
		ns = lvb_ns(t0);
		best = ns < best ? ns : best;
	}
	sink = x;
	ps_int = best * 1000 / 50000000u;
	ps_l1 = lvb_chase((uint32_t *)(void *)a, (32u << 10) / 4 / 2, 20000000u);
	ps_l2 = lvb_chase((uint32_t *)(void *)a, (512u << 10) / 4, 20000000u);
	ps_ram = lvb_chase((uint32_t *)(void *)a, LVB_BIG / 4, 4000000u);
	best = ~0ull;
	for (int r = 0; r < 3; r++) {
		t0 = mach_absolute_time();
		memset(a, r + 1, LVB_BIG);
		ns = lvb_ns(t0);
		best = ns < best ? ns : best;
	}
	mb_set = (uint64_t)(LVB_BIG >> 20) * 1000000000ull / best;
	best = ~0ull;
	for (int r = 0; r < 3; r++) {
		t0 = mach_absolute_time();
		memcpy(b, a, LVB_BIG);
		ns = lvb_ns(t0);
		best = ns < best ? ns : best;
	}
	mb_copy = (uint64_t)(LVB_BIG >> 20) * 1000000000ull / best;
	best = ~0ull;
	for (int r = 0; r < 3; r++) {
		const uint64_t *q = (const uint64_t *)(const void *)a;
		uint64_t sum = 0;
		t0 = mach_absolute_time();
		for (uint32_t k = 0; k < LVB_BIG / 8; k++) {
			sum += q[k];
		}
		ns = lvb_ns(t0);
		sink = sum;
		best = ns < best ? ns : best;
	}
	(void)sink;
	mb_read = (uint64_t)(LVB_BIG >> 20) * 1000000000ull / best;
	printf("LVBENCH cpu %d midr %#llx (now on %d): int %llu ps/step | chase 16K %llu 512K %llu 64M %llu ps/step | "
	    "64M memset %llu memcpy %llu read %llu MB/s@NL@", cpu, midr, cpu_number(), ps_int, ps_l1, ps_l2, ps_ram, mb_set, mb_copy,
	    mb_read);
}

static void
lv_bench_thread(void *arg, __unused wait_result_t wr)
{
	uint32_t secs = (uint32_t)(uintptr_t)arg, mask = ~0u;
	vm_offset_t a = 0, b = 0;

	PE_parse_boot_argn("lv_bench_cpus", &mask, sizeof(mask));
	delay_for_interval(secs, NSEC_PER_SEC);
	if (kmem_alloc(kernel_map, &a, LVB_BIG, KMA_DATA | KMA_ZERO, VM_KERN_MEMORY_DIAG) != KERN_SUCCESS ||
	    kmem_alloc(kernel_map, &b, LVB_BIG, KMA_DATA | KMA_ZERO, VM_KERN_MEMORY_DIAG) != KERN_SUCCESS) {
		printf("LVBENCH: no memory@NL@");
		return;
	}
	printf("LVBENCH: starts@NL@");
	for (int cpu = 0; cpu < 8; cpu++) {
		processor_t to = (mask >> cpu) & 1 ? cpu_to_processor(cpu) : PROCESSOR_NULL;
		if (to == PROCESSOR_NULL) {
			continue;
		}
		(void)thread_bind(to);
		thread_block(THREAD_CONTINUE_NULL);
		lvb_one(cpu, (uint8_t *)a, (uint8_t *)b);
	}
	(void)thread_bind(PROCESSOR_NULL);
	thread_block(THREAD_CONTINUE_NULL);
	kmem_free(kernel_map, a, LVB_BIG);
	kmem_free(kernel_map, b, LVB_BIG);
	printf("LVBENCH: done@NL@");
}

void
lv_bench_start(void)
{
	uint32_t secs = 0;
	thread_t t;

	if (PE_parse_boot_argn("lv_bench", &secs, sizeof(secs)) && secs != 0 &&
	    kernel_thread_start(lv_bench_thread, (void *)(uintptr_t)secs, &t) == KERN_SUCCESS) {
		thread_deallocate(t);
	}
}
'''.replace('@NL@', NL)
open(p, 'w', newline='').write(s)

p = f'{tree}/bsd/dev/sweet_sample.c'
s = open(p, newline='').read()
old = '''void
sweet_sample_start(void)
{
	thread_t thread;
'''
assert s.count(old) == 1
s = s.replace(old, '''extern void lv_bench_start(void);        /* lavender: mk_bench.py */

void
sweet_sample_start(void)
{
	thread_t thread;
	lv_bench_start();
''')
open(p, 'w', newline='').write(s)
print('ok')
