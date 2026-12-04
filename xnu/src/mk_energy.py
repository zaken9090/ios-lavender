"""lavender mixed granule: an energy model places small background threads on Silver (patch 1255).

Measured 2026-12-04 (runs em1 / em2, xnu 1252-1253 lv:burn, battery current against idle, tools/emodel.py), per busy
core, the integer workload (mode 0, four cores):
  Gold   1113 MHz 177 mW, 1401 210, 1747 326, 1958 443, 2150 581, 2208 ~560 (thermally capped in the 4-core run)
  Silver 1114 MHz  98 mW, 1402 135, 1747 161 (rail fixed at 872 mV)
Work per clock: Gold / Silver 1.0-1.08 on these simple loops (stock DT "efficiency" 1638 / 1024 = 1.6 for real code);
the model uses lv_em_ipc = 130 (1.3). Work per mJ: Silver ~1200, Gold ~700 at 1113-1401 MHz, ~400 at the top.

A thread may be placed on the E cluster by the model (preferred cluster, and the 4 KiB gate lets it run there) when:
  - it belongs to an auto-shadowed process (not backboardd / SpringBoard, lv_mix_noauto) and not to the foreground
    application, and its bucket is utility or background (lv_em=2: default too), not boosted to default priority;
  - it fits: its recent CPU share (sched_usage, decayed 5/8 a second: share = usage * 3 / 8 s) times the Gold
    capacity at the Gold clock now is at most lv_em_fit % (80) of a Silver core's capacity - a thread that would run
    slower than it needs stays on (or goes back to) Gold;
  - Silver has room: the E cluster's load average for its bucket below lv_em_eload (192 = 0.75 a core, 24.8);
  - it is cheaper: energy per unit of work on Silver at its clock below Gold's at the clock now (lv_em_margin %, 100).
Capacity = MHz (Silver), MHz * lv_em_ipc / 100 (Gold); power from the tables above, linear between the steps.
The 1248 overflow (Gold load average >= lv_mix_load) is kept for everything else.
Line "LVMIX em: to E N, no fit F, E busy B, dearer D (lv_em E, ipc I)".

usage: python mk_energy.py XNU_TREE   (after mk_mixtrim.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


M = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(M, '''static volatile bool cd_running;
''', '''static volatile bool cd_running;

/* lavender (mk_energy.py): the Gold PLL L now, for the scheduler's energy model */
extern "C" uint32_t lv_gold_l_now(void);
extern "C" uint32_t
lv_gold_l_now(void)
{
	uint32_t c = cd_cur;
	return c != 0 ? c : (gold_want != 0 ? gold_want : 91);
}
''')
patch(M, '''static void silver_set(uint32_t l);

/* lavender (mk_burn.py): lv:silver L */
''', '''static void silver_set(uint32_t l);
extern "C" {
uint32_t lv_silver_l_now = 91;                  /* lavender (mk_energy.py): the Silver PLL L, for the energy model */
}

/* lavender (mk_burn.py): lv:silver L */
''')
patch(M, '''	silver_set(l);
	return 0;
}
''', '''	silver_set(l);
	lv_silver_l_now = l;            /* (mk_energy.py) */
	return 0;
}
''')
patch(M, '''			silver_set(silver_l);
''', '''			silver_set(silver_l);
			lv_silver_l_now = silver_l;     /* (mk_energy.py) */
''')

C = f'{tree}/osfmk/kern/sched_clutch.c'
patch(C, '''static inline bool
lv_mix_overflow(thread_t thread)
{
''', '''/* lavender (mk_energy.py): the energy model (see xnu/src/mk_energy.py for the numbers) */
extern uint32_t lv_gold_l_now(void);
extern uint32_t lv_silver_l_now;
uint64_t lv_em_yes, lv_em_nofit, lv_em_busy, lv_em_dear;
uint32_t lv_em = 1, lv_em_ipc = 130;
static uint32_t lv_em_fit = 80, lv_em_eload = 192, lv_em_margin = 100;
static uint64_t lv_em_sec;              /* one second in absolute time; 0 = not read yet */

static const uint16_t lv_em_gmhz[] = { 1113, 1401, 1747, 1958, 2150, 2208 };
static const uint16_t lv_em_gmw[] = { 177, 210, 326, 443, 581, 581 };
static const uint16_t lv_em_smhz[] = { 1114, 1402, 1747 };
static const uint16_t lv_em_smw[] = { 98, 135, 161 };

/* power of a busy core at mhz, linear between the measured steps */
static uint32_t
lv_em_power(const uint16_t *mhz, const uint16_t *mw, unsigned n, uint32_t f)
{
	if (f <= mhz[0]) {
		return (uint32_t)mw[0] * f / mhz[0];
	}
	for (unsigned i = 1; i < n; i++) {
		if (f <= mhz[i]) {
			return mw[i - 1] + (uint32_t)(mw[i] - mw[i - 1]) * (f - mhz[i - 1]) / (uint32_t)(mhz[i] - mhz[i - 1]);
		}
	}
	return (uint32_t)mw[n - 1] * f / mhz[n - 1];
}

static bool
lv_em_prefers_e(thread_t thread)
{
	sched_bucket_t b = thread->th_sched_bucket;

	if (__improbable(lv_em_sec == 0)) {
		(void)PE_parse_boot_argn("lv_em", &lv_em, sizeof(lv_em));
		(void)PE_parse_boot_argn("lv_em_ipc", &lv_em_ipc, sizeof(lv_em_ipc));
		(void)PE_parse_boot_argn("lv_em_fit", &lv_em_fit, sizeof(lv_em_fit));
		(void)PE_parse_boot_argn("lv_em_eload", &lv_em_eload, sizeof(lv_em_eload));
		(void)PE_parse_boot_argn("lv_em_margin", &lv_em_margin, sizeof(lv_em_margin));
		uint64_t sec;
		nanoseconds_to_absolutetime(NSEC_PER_SEC, &sec);
		lv_em_sec = sec;
	}
	if (lv_em == 0 || lv_mix_e_cluster < 0 || thread->map == kernel_map || thread->sched_pri >= BASEPRI_DEFAULT) {
		return false;
	}
	if (b != TH_BUCKET_SHARE_UT && b != TH_BUCKET_SHARE_BG && !(lv_em >= 2 && b == TH_BUCKET_SHARE_DF)) {
		return false;
	}
	if (!pmap_shadow_thread_auto(thread) || lv_mix_fg_thread(thread)) {
		return false;
	}
	uint32_t gmhz = lv_gold_l_now() * 192 / 10, smhz = lv_silver_l_now * 192 / 10;
	uint64_t capg = (uint64_t)gmhz * lv_em_ipc / 100, caps = smhz;
	uint64_t share = (uint64_t)thread->sched_usage * 3000 / (8 * lv_em_sec);        /* per mille of the time */
	if (share > 1000) {
		share = 1000;
	}
	if (share * capg > (uint64_t)lv_em_fit * 10 * caps) {
		lv_em_nofit++;
		return false;
	}
	processor_set_t e = pset_array[lv_mix_e_cluster];
	if (e == PROCESSOR_SET_NULL || os_atomic_load(&e->pset_load_average[b], relaxed) >= lv_em_eload) {
		lv_em_busy++;
		return false;
	}
	uint64_t eg = (uint64_t)lv_em_power(lv_em_gmhz, lv_em_gmw, 6, gmhz) * 4096 / (capg ? capg : 1);
	uint64_t es = (uint64_t)lv_em_power(lv_em_smhz, lv_em_smw, 3, smhz) * 4096 / (caps ? caps : 1);
	if (es * 100 > eg * lv_em_margin) {
		lv_em_dear++;
		return false;
	}
	lv_em_yes++;
	return true;
}

static inline bool
lv_mix_overflow(thread_t thread)
{
''')
patch(C, '''	       !lv_mix_overflow(thread);
}
''', '''	       !lv_mix_overflow(thread) && !lv_em_prefers_e(thread);      /* (mk_energy.py) */
}
''')
patch(C, '''		return (uint32_t)lv_mix_e_cluster;
	}
#endif
	sched_clutch_t clutch = sched_clutch_for_thread(thread);
''', '''		return (uint32_t)lv_mix_e_cluster;
	}
	if (__improbable(lv_mix_e_cluster >= 0) && lv_em_prefers_e(thread)) {
		return (uint32_t)lv_mix_e_cluster;      /* lavender (mk_energy.py): cheaper there and it fits */
	}
#endif
	sched_clutch_t clutch = sched_clutch_for_thread(thread);
''')

S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(S, '''	if (lv_mix_auto != 0) {
		/* (mk_mixauto.py) */
''', '''	{
		/* (mk_energy.py) */
		extern uint64_t lv_em_yes, lv_em_nofit, lv_em_busy, lv_em_dear;
		extern uint32_t lv_em, lv_em_ipc;
		printf("LVMIX em: to E %llu, no fit %llu, E busy %llu, dearer %llu (lv_em %u, ipc %u)\\n", lv_em_yes, lv_em_nofit,
		    lv_em_busy, lv_em_dear, lv_em, lv_em_ipc);
	}
	if (lv_mix_auto != 0) {
		/* (mk_mixauto.py) */
''')
print('ok')
