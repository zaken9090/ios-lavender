"""DIAG (not for the repo's main): what a GPU that stands still is waiting for.

At a hang report: the command buffers of the oldest submission that is not done (not the fetcher's, which is two further), who gave
the submissions around it, and each countable of SP, HLSQ, CP, UCHE and TP through a spare counter for a millisecond: the ones that
tick name the state. lv_gpu_solo=1: nothing else in the ring while a submission runs; 2: only when another process gave the last one."""
import sys
t = sys.argv[1]
def patch(rel, pairs):
    p = t + '/' + rel
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (rel, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)

patch('iokit/Kernel/arm/TopazAdreno.cpp', [
('''static void
tlb_flush(void)
{
	__asm__ volatile ("dsb sy" ::: "memory");
''', '''/*
 * DIAG (mk_gpusweep.py): the flushes of the GPU's translation cache: how many, when; lv_gpu_tlbidle=1 waits (to 50 ms)
 * until the GPU has done all it was given before a flush; lv_gpu_tlbstress=N flushes every N us from a timer.
 */
static uint32_t lv_tlb_n, lv_tlb_waited, lv_tlb_busy;
static uint64_t lv_tlb_at[64];
static int lv_tlb_idle = -1;

static void
tlb_flush(void)
{
	if (lv_tlb_idle < 0) {
		lv_tlb_idle = 0;
		(void)PE_parse_boot_argn("lv_gpu_tlbidle", &lv_tlb_idle, sizeof(lv_tlb_idle));
	}
	if (ready && mem.va != NULL) {
		int i = 0;
		for (; i < 1000; i++) {
			sweet_dcache_flush((vm_offset_t)mem.va, 64);
			if ((int32_t)(*(volatile uint32_t *)mem.va - seqno) >= 0) {
				break;
			}
			if (lv_tlb_idle != 1) {
				i = 1000;
				break;
			}
			IODelay(50);
		}
		lv_tlb_waited += i != 0 && i < 1000;
		lv_tlb_busy += i == 1000;
	}
	lv_tlb_at[lv_tlb_n++ & 63] = mach_absolute_time();
	__asm__ volatile ("dsb sy" ::: "memory");
'''),
('''void
redwood_gpu_mapped(void)
{
	if (tables_dirty) {
		tables_dirty = false;
		tlb_flush();
	}
}
''', '''void
redwood_gpu_mapped(void)
{
	/* DIAG (mk_gpusweep.py): lv_gpu_tlbmap=0: no flush after entering pages where none were (unmapping flushed) */
	static int after_map = -1;
	if (after_map < 0) {
		after_map = 1;
		(void)PE_parse_boot_argn("lv_gpu_tlbmap", &after_map, sizeof(after_map));
	}
	if (tables_dirty) {
		tables_dirty = false;
		if (after_map != 0) {
			tlb_flush();
		}
	}
}

/* DIAG (mk_gpusweep.py): lv_gpu_tlbstress=N */
static thread_call_t lv_tlb_stress_call;
static uint32_t lv_tlb_stress_us;

static void
lv_tlb_stress(__unused thread_call_param_t p0, __unused thread_call_param_t p1)
{
	uint64_t deadline;

	if (ready && smmu_on) {
		tlb_flush();
	}
	clock_interval_to_deadline(lv_tlb_stress_us, NSEC_PER_USEC, &deadline);
	thread_call_enter_delayed(lv_tlb_stress_call, deadline);
}

extern "C" void lv_tlb_stress_start(void);
void
lv_tlb_stress_start(void)
{
	if (lv_tlb_stress_call == NULL && PE_parse_boot_argn("lv_gpu_tlbstress", &lv_tlb_stress_us, sizeof(lv_tlb_stress_us)) &&
	    lv_tlb_stress_us >= 50) {
		lv_tlb_stress_call = thread_call_allocate(lv_tlb_stress, NULL);
		IOLog("TopazGPU: DIAG a flush of the translation cache every %u us\\n", lv_tlb_stress_us);
		lv_tlb_stress(NULL, NULL);
	}
}
'''),
('''#include <mach/mach_time.h>
''', '''#include <mach/mach_time.h>
#include <kern/thread_call.h>           /* DIAG (mk_gpusweep.py) */
#include <kern/clock.h>
'''),
('''/* IBs then CACHE_FLUSH_TS writing the submission's number to mem+0 (TopazGpuW HwSubmit). 0: ring full. */
''', '''/* DIAG (mk_gpusweep.py): the last submissions: who gave them, their command buffers */
#define LV_SUBS 64
static struct {
	uint32_t fence, count, words[3], tlb0;
	uint64_t addr[3], at;
	char who[12];
} lv_subs[LV_SUBS];
extern "C" {
char lv_gpu_submitter[12];
}

/* IBs then CACHE_FLUSH_TS writing the submission's number to mem+0 (TopazGpuW HwSubmit). 0: ring full. */
'''),
('''	uint32_t fence = seqno;
	emit(pkt7(CP_EVENT_WRITE, 4));
''', '''	uint32_t fence = seqno;
	{
		/* DIAG (mk_gpusweep.py) */
		__typeof__(lv_subs[0]) *e = &lv_subs[fence % LV_SUBS];
		e->fence = fence;
		e->count = count;
		e->tlb0 = lv_tlb_n;
		e->at = mach_absolute_time();
		lv_tlb_stress_start();
		for (uint32_t i = 0; i < 3; i++) {
			e->addr[i] = i < count ? addresses[i] : 0;
			e->words[i] = i < count ? words[i] : 0;
		}
		strlcpy(e->who, lv_gpu_submitter, sizeof(e->who));
	}
	emit(pkt7(CP_EVENT_WRITE, 4));
'''),
('''static void
hang_dump(const char *why, uint64_t ib1)
{
''', '''/* DIAG (mk_gpusweep.py): a word of GPU memory behind the SMMU */
static bool
hang_peek(uint64_t at, uint32_t *out)
{
	uint64_t *t = gpu_identity ? NULL : l3_for(at, false);
	uint64_t pte = t != NULL ? t[(at >> 12) & 511] : 0;
	if ((pte & 1) == 0 || (at & 3) != 0) {
		return false;
	}
	*out = ml_phys_read_word_64((pte & 0xffffffff000ull) + (at & 0xfff));
	return true;
}

/*
 * DIAG: what a buffer of commands points at, as the GPU reads it now: the programs and constants loaded from memory
 * (CP_LOAD_STATE4, source 2) and the start of the buffers given to a kernel (state block 15, kind 2: addresses)
 */
static void
hang_follow(const char *why, const char *of, uint64_t at, uint32_t n)
{
	char name[40];
	uint32_t shown = 0;

	for (uint32_t k = 0; k < n && shown < 40;) {
		uint32_t x, w[3];
		if (!hang_peek(at + 4ull * k, &x)) {
			return;
		}
		if ((x >> 28) == 4) {
			k += 1 + (x & 0x7f);
			continue;
		}
		if ((x >> 28) != 7) {
			k++;
			continue;
		}
		const uint32_t cnt = x & 0x3fff;
		if (((x >> 16) & 0x7f) == 0x30 && cnt >= 3 && hang_peek(at + 4ull * k + 4, &w[0]) && hang_peek(at + 4ull * k + 8, &w[1]) &&
		    hang_peek(at + 4ull * k + 12, &w[2])) {
			const uint32_t src = (w[0] >> 16) & 3, block = (w[0] >> 18) & 15, units = w[0] >> 22, kind = w[1] & 3;
			if (src == 2) {
				const uint32_t words = kind == 0 ? units * 32 : units * 4;
				snprintf(name, sizeof(name), "%s.%s%u@%x", of, kind == 0 ? "CODE" : "CONST", block, k);
				hang_words(why, name, (w[1] & ~3u) | ((uint64_t)w[2] << 32), words < 96 ? words : 96);
				shown++;
			} else if (src == 0 && block == 15 && kind == 2) {
				for (uint32_t u = 0; u < units && u < 6 && 3 + 2 * u + 1 < cnt; u++) {
					uint32_t lo, hi;
					if (hang_peek(at + 4ull * (k + 3 + 2 * u) + 4, &lo) && hang_peek(at + 4ull * (k + 3 + 2 * u) + 8, &hi) && (lo | hi) != 0) {
						snprintf(name, sizeof(name), "%s.BUF%u@%x", of, u, k);
						hang_words(why, name, lo | ((uint64_t)hi << 32), 16);
						shown++;
					}
				}
			}
		}
		k += 1 + cnt;
	}
}

/* DIAG: the oldest submission that is not done, in full, and who gave the ones around it */
static void
hang_subs(const char *why)
{
	const uint32_t done = mem.va ? *(volatile uint32_t *)mem.va : 0;
	char name[24];

	for (uint32_t f = done - 4; f != done + 4; f++) {
		const __typeof__(lv_subs[0]) *e = &lv_subs[f % LV_SUBS];
		if (e->fence != f || f == 0) {
			continue;
		}
		IOLog("TopazGPU: %s: submission %u%s by %s: %u buffers: %llx+%u %llx+%u %llx+%u\\n", why, f,
		    f == done + 1 ? " (THE OLDEST NOT DONE)" : f <= done ? " (done)" : "", e->who, e->count, e->addr[0], e->words[0],
		    e->addr[1], e->words[1], e->addr[2], e->words[2]);
	}
	const __typeof__(lv_subs[0]) *e = &lv_subs[(done + 1) % LV_SUBS];
	if (e->fence != done + 1) {
		return;
	}
	{
		/* the flushes of the translation cache around the moment it was given: microseconds after it (before: negative) */
		char line[200];
		int len = 0;
		uint32_t after = 0;
		for (uint32_t k = lv_tlb_n > 64 ? lv_tlb_n - 64 : 0; k != lv_tlb_n; k++) {
			const uint64_t t = lv_tlb_at[k & 63];
			uint64_t ns;
			absolutetime_to_nanoseconds(t >= e->at ? t - e->at : e->at - t, &ns);
			after += t >= e->at;
			if (ns < 3000000000ull && len < 180 && (t >= e->at ? after <= 8 : k + 3 >= e->tlb0)) {
				len += snprintf(line + len, sizeof(line) - (size_t)len, " %s%llu", t >= e->at ? "" : "-", ns / 1000);
			}
		}
		line[len] = 0;
		IOLog("TopazGPU: %s: TLB flushes: %u since it was given (%u of %u in all), %u waited for the GPU, %u under work; us:%s\\n", why,
		    lv_tlb_n - e->tlb0, lv_tlb_n, seqno, lv_tlb_waited, lv_tlb_busy, line);
	}
	for (uint32_t i = 0, nested = 0; i < e->count && i < 3; i++) {
		const uint32_t n = e->words[i] < 700 ? e->words[i] : 700;
		snprintf(name, sizeof(name), "HUNG%u", i);
		hang_words(why, name, e->addr[i], n);
		for (uint32_t k = 0; k + 3 < n && nested < 4; k++) {
			uint32_t w[4];
			if (!hang_peek(e->addr[i] + 4ull * k, &w[0]) || w[0] != 0x70bf8003 || !hang_peek(e->addr[i] + 4ull * k + 4, &w[1]) ||
			    !hang_peek(e->addr[i] + 4ull * k + 8, &w[2]) || !hang_peek(e->addr[i] + 4ull * k + 12, &w[3])) {
				continue;
			}
			snprintf(name, sizeof(name), "HUNG%u.IB2@%x", i, k);
			hang_words(why, name, w[1] | ((uint64_t)w[2] << 32), (w[3] & 0xfffff) < 900 ? (w[3] & 0xfffff) : 900);
			hang_follow(why, name, w[1] | ((uint64_t)w[2] << 32), (w[3] & 0xfffff) < 900 ? (w[3] & 0xfffff) : 900);
			nested++;
		}
	}
}

/* DIAG: which countables tick while nothing gets on: each through a spare counter for a millisecond */
static void
hang_sweep(const char *why, const char *name, uint32_t sel, uint32_t lo, uint32_t n)
{
	char line[400];
	int at = 0;
	const uint32_t was = gpu_rd(sel);

	line[0] = 0;
	for (uint32_t c = 0; c < n && at < (int)sizeof(line) - 24; c++) {
		gpu_wr(sel, c);
		IODelay(50);
		const uint32_t a = gpu_rd(lo);
		IODelay(1000);
		const uint32_t d = gpu_rd(lo) - a;
		if (d != 0) {
			at += snprintf(line + at, sizeof(line) - at, " %u:%u", c, d);
		}
	}
	gpu_wr(sel, was);
	IOLog("TopazGPU: %s: %s countables moving in 1 ms:%s\\n", why, name, at ? line : " none");
}

static void
hang_dump(const char *why, uint64_t ib1)
{
'''),
('''	hang_words(why, "IB1", ib1, gpu_identity ? 352 : words);
	hang_words(why, "IB2", ib2, 64);
''', '''	hang_words(why, "IB1", ib1, gpu_identity ? 352 : words);
	hang_words(why, "IB2", ib2, 64);
	{
		/* DIAG (mk_gpusweep.py) */
		uint32_t sweep = 1;
		(void)PE_parse_boot_argn("lv_gpu_sweep", &sweep, sizeof(sweep));
		if (sweep != 0) {
			IOLog("TopazGPU: %s: ECO RB %08x VPC %08x HLSQ %08x SP %08x, RBBM_STATUS %08x\\n", why, gpu_rd(0xcc4), gpu_rd(0xe60),
			    gpu_rd(0xe04), gpu_rd(0xec0), gpu_rd(0x4f5));
			hang_sweep(why, "SP", 0x0edb, 0x043e, 65);
			hang_sweep(why, "HLSQ", 0x0e17, 0x03e6, 15);
			hang_sweep(why, "CP", 0x0bb7, 0x03ae, 31);
			hang_sweep(why, "UCHE", 0x0ea7, 0x0416, 31);
			hang_sweep(why, "TP", 0x0f17, 0x0426, 42);
			hang_subs(why);
		}
	}
'''),
])

patch('iokit/Kernel/arm/RedwoodGPU.cpp', [
('''	request->fence = redwood_gpu_submit(addresses, words, count);
	if (request->fence == 0 && !gGPUReported) {
''', '''	{
		/* DIAG (mk_gpusweep.py): lv_gpu_solo=1: nothing else in the ring while a submission runs; 2: after another process's */
		extern char lv_gpu_submitter[12];
		static int solo = -1, last_pid;
		if (solo < 0) {
			solo = 0;
			(void)PE_parse_boot_argn("lv_gpu_solo", &solo, sizeof(solo));
		}
		const int pid = proc_selfpid();
		if (solo == 1 || (solo == 2 && pid != last_pid)) {
			for (uint32_t last; (last = redwood_gpu_last()) != 0 && !redwood_gpu_done(last) && !gGPUReported;) {
				(void)gpuWait(last, 3000);
			}
		}
		last_pid = pid;
		proc_selfname(lv_gpu_submitter, 12);
	}
	request->fence = redwood_gpu_submit(addresses, words, count);
	if (request->fence == 0 && !gGPUReported) {
'''),
])
print('mk_gpusweep: ok')
