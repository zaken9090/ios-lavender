"""lavender: the Silver cluster's clock and rail follow its load (patch 1345).

Idle, screen off, no radios (runs pb3, pb6, pb7 on 2026-12-09): 632 mW with the Silver cluster at its fixed
1747 MHz / 872 mV, 602 mW at 1113 MHz, 544 mW with the cluster off (cpus=4). So the idle cluster costs
88 mW, 30 of them for the clock alone.

The Gold governor's thread (mk_cpudvfs.py, every 100 ms) now steps Silver too: L 58 / 73 / the boot L
(1113.6 / 1401.6 / 1747.2 MHz), up to the top at once when the busiest Silver core is at lv_cpu_dvfs_up %
or at a touch, down after lv_cpu_dvfs_hold quiet periods. PM660 S1 goes with it: the boot value (872 mV)
at the top, lv_silver_mv_mid (808) at 1401 MHz, lv_silver_mv_lo (768) at 1113 MHz - this chip's stock
open-loop values are 777 and 695 mV there (mk_silverclock.py). The rail goes up before the clock and down
after it, in one two-byte SPMI write with a read-back (as S3 for Gold); a write that is not taken puts the
rail back at the boot value and switches the voltage steps off.
silver_set() mapped its clock register again at every call (a permanent mapping each time: the first try,
boot sd1, ended in "kmem_alloc ... failed" from io_map) - now once; the governor's steps wait 50 us, not 1 ms.
lv_silver_dvfs=0: the fixed clock as before; lv_silver_volt=0: clock steps only; lv_silver_min_l.
"lv:silver L" (a manual clock) switches the governor's Silver part off. A line "LVS" every second.

usage: python mk_silverdvfs.py XNU_TREE   (after mk_idledef.py)
"""
import sys

tree = sys.argv[1]


def patch(path, subs):
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp', [('''static void silver_set(uint32_t l);
''', '''static void silver_set(uint32_t l);
static bool sv_quiet;                           /* (mk_silverdvfs.py: the governor's steps are not logged one by one) */
static void sv_manual(void);
'''), ('''	if (ml_get_cpu_count() <= 4 || l < 58 || l > 96) {
		return -1;
	}
	silver_set(l);
''', '''	if (ml_get_cpu_count() <= 4 || l < 58 || l > 96) {
		return -1;
	}
	sv_manual();                    /* (mk_silverdvfs.py) */
	silver_set(l);
'''), ('''	volatile uint32_t *rcg = (volatile uint32_t *)ml_io_map(SILVER_RCG_PA, 0x1000);
	if (rcg == NULL || pll_silver == NULL || l < 58 || l > 96) {''', '''	/* mapped once: a mapping is permanent, and the governor (mk_silverdvfs.py) comes here many times a minute */
	static volatile uint32_t *rcg;
	if (rcg == NULL) {
		rcg = (volatile uint32_t *)ml_io_map(SILVER_RCG_PA, 0x1000);
	}
	if (rcg == NULL || pll_silver == NULL || l < 58 || l > 96) {'''), ('''	pll_silver[0] = 2;
	__asm__ volatile ("dsb sy" ::: "memory");
	IODelay(1000);
	pll_silver[0] = 6;
	__asm__ volatile ("dsb sy" ::: "memory");
	IODelay(1000);
''', '''	pll_silver[0] = 2;
	__asm__ volatile ("dsb sy" ::: "memory");
	IODelay(sv_quiet ? 50 : 1000);          /* (the governor's steps: as Gold's fast ones) */
	pll_silver[0] = 6;
	__asm__ volatile ("dsb sy" ::: "memory");
	IODelay(sv_quiet ? 50 : 1000);
'''), ('''	IOLog("LV SILVER: L %u -> %u (%u MHz): %s, rcg cfg %#x\\n", was, l, l * 192 / 10,
	    locked ? "set" : "PLL DID NOT LOCK, Silver left on XO (19.2 MHz)", rcg[0x54 / 4]);
''', '''	if (!locked || !sv_quiet) {
		IOLog("LV SILVER: L %u -> %u (%u MHz): %s, rcg cfg %#x\\n", was, l, l * 192 / 10,
		    locked ? "set" : "PLL DID NOT LOCK, Silver left on XO (19.2 MHz)", rcg[0x54 / 4]);
	}
'''), ('''/* SweetHID.cpp: a touch report came - the top step at once */
extern "C" void lv_cpu_touch(void);
''', '''#if defined(TOPAZ_4K) || defined(TOPAZ_MIXED)
/* ---- lavender (mk_silverdvfs.py): the Silver cluster's clock and rail (PM660 S1) by its load ---- */
#define SV_STEPS 3
static const uint32_t sv_step[SV_STEPS] = { 58, 73, 91 };       /* 1113.6, 1401.6, 1747.2 MHz */
static uint32_t sv_on = 1, sv_volt = 1, sv_mv_lo = 768, sv_mv_mid = 808, sv_min = 58;
static uint32_t sv_cur, sv_max, sv_boot_mv, sv_now_mv, sv_top, sv_below, sv_ups, sv_downs, sv_rounds;
static uint32_t sv_lb[4], sv_la[4];
static uint64_t sv_at[SV_STEPS], sv_last, sv_said;
static bool sv_ready;

/* S1's set point (0x40) or the value in force (0x42), in mV; 0 = unreadable */
static uint32_t
sv_rd(unsigned reg)
{
	uint8_t lo = 0, hi = 0;

	if (lv_pmic_byte(0, (CV_SID << 16) | (0x1400 + reg), &lo) != 0 ||
	    lv_pmic_byte(0, (CV_SID << 16) | (0x1400 + reg + 1), &hi) != 0) {
		return 0;
	}
	return ((uint32_t)hi << 8) | lo;
}

static uint32_t
sv_mv_for(uint32_t l)
{
	uint32_t mv = l <= 58 ? sv_mv_lo : l <= 73 ? sv_mv_mid : sv_boot_mv;
	return mv > sv_boot_mv ? sv_boot_mv : mv;
}

/* one two-byte write, as S3 for Gold; false = not taken */
static bool
sv_rail(uint32_t mv)
{
	if (mv == sv_now_mv) {
		return true;
	}
	if (mv < 700 || mv > sv_boot_mv) {
		return false;
	}
	if (lv_pmic_word((CV_SID << 16) | (0x1400 + 0x40), (uint16_t)mv) != 0 || sv_rd(0x40) != mv) {
		return false;
	}
	sv_now_mv = mv;
	return true;
}

static void
sv_volt_off(const char *why)
{
	bool back = sv_rail(sv_boot_mv);

	sv_volt = 0;
	if (!back) {
		sv_on = 0;                              /* (the clock stays where the rail is known to carry it) */
	}
	IOLog("LVS rail: %s: S1 %s (set point %u mV), voltage steps off%s\\n", why, back ? "back at the boot value" : "NOT restored",
	    sv_rd(0x40), back ? "" : ", clock steps too");
}

/* the rail before the clock on the way up, after it on the way down */
static void
sv_go(uint32_t l)
{
	uint32_t mv = sv_mv_for(l);

	if (sv_volt && mv > sv_now_mv) {
		if (!sv_rail(mv)) {
			sv_volt_off("a step up was not taken");
			if (!sv_on) {
				return;
			}
		}
		IODelay(500);
	}
	silver_set(l);
	lv_silver_l_now = l;
	sv_ups += l > sv_cur;
	sv_downs += l < sv_cur;
	sv_cur = l;
	if (sv_volt && mv < sv_now_mv && !sv_rail(mv)) {
		sv_volt_off("a step down was not taken");
	}
}

/* lv:silver L: the clock is the user's from now on, at the boot voltage */
static void
sv_manual(void)
{
	if (sv_ready && sv_on && sv_volt && !sv_rail(sv_boot_mv)) {
		IOLog("LVS rail: S1 did not go back to %u mV for a manual clock\\n", sv_boot_mv);
	}
	sv_on = 0;
	sv_quiet = false;
}

/* with the Gold cores' sample: the busiest Silver core's share */
static void
sv_sample(void)
{
	sv_top = 0;
	for (int i = 0; i < 4 && 4 + i <= ml_get_max_cpu_number(); i++) {
		processor_t p = cpu_to_processor(4 + i);
		integer_t t[4] = { 0, 0, 0, 0 };
		mach_msg_type_number_t n = 4;
		host_t host = HOST_NULL;
		if (p == PROCESSOR_NULL || processor_info(p, PROCESSOR_CPU_LOAD_INFO, &host, (processor_info_t)t, &n) != KERN_SUCCESS) {
			continue;
		}
		uint32_t b = (uint32_t)t[0] + (uint32_t)t[1] + (uint32_t)t[3], a = b + (uint32_t)t[2];
		uint32_t db = b - sv_lb[i], da = a - sv_la[i], pct = da != 0 ? db * 100 / da : 0;
		sv_lb[i] = b;
		sv_la[i] = a;
		sv_top = pct > sv_top ? pct : sv_top;
	}
}

/* every round of the governor's thread */
static void
sv_turn(bool sampled, bool touch, uint64_t now, uint64_t second_abs)
{
	if (!sv_on || ml_get_cpu_count() <= 4) {
		return;
	}
	if (!sv_ready) {
		if (++sv_rounds < 100) {
			return;                         /* (the boot's own lv_silver_l first) */
		}
		sv_ready = true;
		(void)PE_parse_boot_argn("lv_silver_dvfs", &sv_on, sizeof(sv_on));
		(void)PE_parse_boot_argn("lv_silver_volt", &sv_volt, sizeof(sv_volt));
		(void)PE_parse_boot_argn("lv_silver_mv_lo", &sv_mv_lo, sizeof(sv_mv_lo));
		(void)PE_parse_boot_argn("lv_silver_mv_mid", &sv_mv_mid, sizeof(sv_mv_mid));
		(void)PE_parse_boot_argn("lv_silver_min_l", &sv_min, sizeof(sv_min));
		sv_max = sv_cur = pll_silver != NULL ? (pll_silver[1] & 0xffff) : 0;
		if (!sv_on || sv_max <= 58 || sv_max > 96) {
			IOLog("LVS: Silver clock steps off (lv_silver_dvfs %u, L %u)\\n", sv_on, sv_max);
			sv_on = 0;
			return;
		}
		sv_boot_mv = sv_now_mv = sv_rd(0x40);
		if (sv_volt && (sv_boot_mv < 840 || sv_boot_mv > 900 || sv_mv_lo < 700 || sv_mv_mid < sv_mv_lo)) {
			IOLog("LVS: S1 set point %u mV (in force %u), low %u, mid %u: voltage steps off\\n", sv_boot_mv, sv_rd(0x42), sv_mv_lo,
			    sv_mv_mid);
			sv_volt = 0;
		}
		sv_quiet = true;
		sv_last = sv_said = now;
		IOLog("LVS on: Silver %u..%u MHz with the Gold governor's periods; S1 %u mV at the top, %u at 1401 MHz, %u at 1113 MHz%s\\n",
		    sv_min * 192 / 10, sv_max * 192 / 10, sv_boot_mv, sv_mv_for(73), sv_mv_for(58), sv_volt ? "" : " (voltage steps off)");
		return;
	}
	for (unsigned i = 0; i < SV_STEPS; i++) {
		if (sv_step[i] >= sv_cur || i == SV_STEPS - 1) {
			sv_at[i] += now - sv_last;
			break;
		}
	}
	sv_last = now;

	uint32_t want = sv_cur;
	if (touch) {
		want = sv_max;
		sv_below = 0;
	} else if (sampled) {
		if (sv_top >= cd_up) {
			want = sv_max;
			sv_below = 0;
		} else {
			uint32_t need = sv_cur * sv_top / cd_up, to = sv_max;
			for (unsigned i = 0; i < SV_STEPS; i++) {
				if (sv_step[i] >= need && sv_step[i] >= sv_min) {
					to = sv_step[i] < sv_max ? sv_step[i] : sv_max;
					break;
				}
			}
			if (to < sv_cur) {
				if (++sv_below >= cd_hold) {
					want = to;
					sv_below = 0;
				}
			} else {
				sv_below = 0;
			}
		}
	}
	if (want != sv_cur) {
		sv_go(want);
	}
	if (now - sv_said >= second_abs) {
		uint64_t all = sv_at[0] + sv_at[1] + sv_at[2], ns = 0;
		absolutetime_to_nanoseconds(now - sv_said, &ns);
		if (!quiet && all != 0) {
			IOLog("LVS %llu ms: 1113 %llu%% 1401 %llu%% 1747 %llu%% | %u ups %u downs | top %u%% | %u mV\\n", ns / 1000000,
			    sv_at[0] * 100 / all, sv_at[1] * 100 / all, sv_at[2] * 100 / all, sv_ups, sv_downs, sv_top,
			    sv_volt ? sv_now_mv : sv_boot_mv);
		}
		sv_at[0] = sv_at[1] = sv_at[2] = 0;
		sv_ups = sv_downs = 0;
		sv_said = now;
	}
}
#endif

/* SweetHID.cpp: a touch report came - the top step at once */
extern "C" void lv_cpu_touch(void);
'''), ('''			sampled = load_at != 0;
			load_at = now;
''', '''#if defined(TOPAZ_4K) || defined(TOPAZ_MIXED)
			sv_sample();                    /* lavender: mk_silverdvfs.py */
#endif
			sampled = load_at != 0;
			load_at = now;
'''), ('''		if (now - said >= second_abs) {
			uint64_t all = 0, ns = 0;
''', '''#if defined(TOPAZ_4K) || defined(TOPAZ_MIXED)
		sv_turn(sampled, touch, now, second_abs);       /* lavender: mk_silverdvfs.py */
#endif
		if (now - said >= second_abs) {
			uint64_t all = 0, ns = 0;
''')])
print('mk_silverdvfs: ok')
