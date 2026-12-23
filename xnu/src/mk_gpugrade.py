"""lavender: thermalmonitord's GPU power target is measured against what this GPU takes (patch 1597).

thermalmonitord's GPU power target (mk_thermalact.py) had one answer: under a line (lv_therm_gpu_mw, 3000 mW)
the GPU was held at 300 MHz. The target is the output of iOS's control loop: once the phone is warm it comes
down about 110 mW every 5 s and stays at 1150 mW for as long as the phone stays warm (lower only far above its
limits). 3000 mW was passed within minutes of camera use, and from then on the GPU ran at less than half of its
clock: Portrait's preview fell from 16.7 to 11.4 pictures a second, and everything else the GPU draws went with it.

The target is a budget in watts for Apple's GPU, which takes several times what the Adreno 512 does. Measured
here (Portrait, GPU 75..80 % busy, the whole phone at the battery): 2.47 W at 647 MHz, 2.45 at 518, 2.40 at 431,
2.21 at 323 - the clock's share is about 0.75 W at the top clock and full load. So the budget is now held
against this GPU: lv_therm_gpu_top_mw (1200, with room for what the GPU makes memory and bus spend) is what it
takes at its top clock, a lower clock takes its share of that, and the fastest step that fits the target is the
top clock the governor may use. At iOS's 1150 mW that is the 518 MHz step, not 300 MHz.

The steps: GPU PLL0 keeps running at twice the top clock; the gfx3d root divides it by 2, 2.5, 3, 3.5 or 4
(647, 518, 431, 370, 323 MHz with the 647 MHz top), so a step is one write to the root - no PLL is touched.
Under the last step the GPU is held at 300 MHz (GPLL0 / 2) as before. A faster step is taken only with 2 % of
the top clock to spare, so a target that sits on a border does not flip the root. The governor (mk_gpudvfs.py)
goes between 300 MHz and that step as it did between 300 and the top. The kernel's own guard (85 C on the chip)
and the battery's still hold 300 MHz.

  lv_therm_gpu_grade=0   as before: under lv_therm_gpu_mw 300 MHz
  lv_therm_gpu_top_mw=N  what the GPU takes at its top clock, mW (1200)
  lv_gpu_cap=MHz         a limit of our own on the top clock (0 none) - to look at one step by itself

Lines "LVGPU limit: top clock A -> B MHz (...)" when the step moves.

usage: python mk_gpugrade.py XNU_TREE   (after mk_cppowner.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(tree + '/iokit/Kernel/arm/TopazRpm.cpp', [(
    '''volatile uint32_t lv_gpu_ios_hot;
''',
    '''volatile uint32_t lv_gpu_ios_hot;
/*
 * lavender (mk_gpugrade.py): a limit takes the top clock down in steps. GPU PLL0 runs at 2 x lv_gpu_hi_mhz; the
 * root divides it by 2, 2.5, 3, 3.5 or 4 (codes 3..7).
 */
extern "C" volatile uint32_t lv_gpu_ios_pm;     /* LavenderMetrics: thermalmonitord's limit, 1/1000 of the top clock; 0, 1000: none */
volatile uint32_t lv_gpu_ios_pm;
static uint32_t lv_gpu_top_div = 3, lv_gpu_cap_mhz;     /* lv_gpu_cap: a limit of our own, MHz (0 none) */
''', 1), (
    '''/* mk_gpupll.py: the top clock is GPU PLL0 / 2 (a second running source), 600 MHz without it; down is GPLL0 / 2 */
static void
lv_gpu_clock(bool high)
{
	if (!high) {
		lv_gpu_rcg(5, 3, 300);
	} else if (lv_gpu_pll_ok) {
		lv_gpu_rcg(1, 3, lv_gpu_hi_mhz);
''',
    '''/* (mk_gpugrade.py) what the root's divider code gives of GPU PLL0, MHz */
static uint32_t
lv_gpu_div_mhz(uint32_t code)
{
	return lv_gpu_hi_mhz * 4 / (code + 1);
}

/* (mk_gpugrade.py) the divider code of the fastest step the limits leave; 0: none of them, 300 MHz it is */
static uint32_t
lv_gpu_grade_step(void)
{
	const uint32_t pm = lv_gpu_ios_pm;
	uint32_t cap = lv_gpu_cap_mhz;

	if (pm != 0 && pm < 1000) {
		uint32_t c = lv_gpu_hi_mhz * pm / 1000;
		c = c == 0 ? 1 : c;             /* (a target of nothing is a limit too: 0 is "none") */
		cap = cap != 0 && cap < c ? cap : c;
	}
	if (cap == 0) {
		return 3;
	}
	if (!lv_gpu_pll_ok) {
		return cap >= 600 ? 3 : 0;      /* GPLL0 has the two clocks only */
	}
	for (uint32_t code = 3; code <= 7; code++) {
		/* up a step only with 2 % of the top clock to spare */
		const uint32_t f = lv_gpu_div_mhz(code);
		if (f + (code < lv_gpu_top_div ? lv_gpu_hi_mhz / 50 : 0) <= cap) {
			return code;
		}
	}
	return 0;
}

/* mk_gpupll.py: the top clock is GPU PLL0 / 2 (a second running source), 600 MHz without it; down is GPLL0 / 2 */
static void
lv_gpu_clock(bool high)
{
	if (!high) {
		lv_gpu_rcg(5, 3, 300);
	} else if (lv_gpu_pll_ok) {
		lv_gpu_rcg(1, lv_gpu_top_div, lv_gpu_div_mhz(lv_gpu_top_div));  /* (mk_gpugrade.py) */
''', 1), (
    '''	PE_parse_boot_argn("lv_gpu_cx_min", &lv_gpu_cx_min, sizeof(lv_gpu_cx_min));
	uint32_t ups = 0, downs = 0;
''',
    '''	PE_parse_boot_argn("lv_gpu_cx_min", &lv_gpu_cx_min, sizeof(lv_gpu_cx_min));
	PE_parse_boot_argn("lv_gpu_cap", &lv_gpu_cap_mhz, sizeof(lv_gpu_cap_mhz));     /* (mk_gpugrade.py) */
	uint32_t ups = 0, downs = 0, held = 0;
''', 1), (
    '''		IOSleep(period);
''',
    '''		IOSleep(period);
		/* (mk_gpugrade.py) the top step the limits leave now */
		const uint32_t step = lv_gpu_grade_step();
		if (step != (held ? 0 : lv_gpu_top_div)) {
			const uint32_t from = held ? 300 : lv_gpu_pll_ok ? lv_gpu_div_mhz(lv_gpu_top_div) : 600;
			LOG("LVGPU limit: top clock %u -> %u MHz (iOS %u of 1000, lv_gpu_cap %u)", from,
			    step == 0 ? 300 : lv_gpu_pll_ok ? lv_gpu_div_mhz(step) : 600, (uint32_t)lv_gpu_ios_pm, lv_gpu_cap_mhz);
			held = step == 0;
			if (step != 0 && step != lv_gpu_top_div) {
				lv_gpu_top_div = step;
				if (high) {
					lv_gpu_clock(true);
				}
			}
		}
''', 1), (
    '''				if (wake_hi && !high && !lv_gpu_hot && !lv_gpu_ios_hot && !lv_gpu_bat) {
''',
    '''				if (wake_hi && !high && !lv_gpu_hot && !lv_gpu_ios_hot && !lv_gpu_bat && !held) {
''', 1), (
    '''			if (lv_gpu_hot || lv_gpu_ios_hot || lv_gpu_bat || scr_off) {
''',
    '''			if (lv_gpu_hot || lv_gpu_ios_hot || lv_gpu_bat || scr_off || held) {
''', 1), (
    '''				LOG("LVDVFS: %u ups, %u downs, %llu %% of the time at %u MHz%s", ups, downs, at_high * 100 / span,
				    lv_gpu_pll_ok ? lv_gpu_hi_mhz : 600, lv_gpu_hot ? " (hot: held at 300)" : "");
''',
    '''				LOG("LVDVFS: %u ups, %u downs, %llu %% of the time at %u MHz%s", ups, downs, at_high * 100 / span,
				    lv_gpu_pll_ok ? lv_gpu_div_mhz(lv_gpu_top_div) : 600, lv_gpu_hot ? " (hot: held at 300)" : "");
''', 1),
])

patch(tree + '/iokit/Kernel/arm/LavenderMetrics.cpp', [(
    '''extern "C" volatile uint32_t lv_gpu_ios_hot;    /* TopazRpm.cpp: 1 = hold 300 MHz */
''',
    '''extern "C" volatile uint32_t lv_gpu_ios_hot;    /* TopazRpm.cpp: 1 = hold 300 MHz */
extern "C" volatile uint32_t lv_gpu_ios_pm;     /* TopazRpm.cpp (mk_gpugrade.py): the top clock's limit, 1/1000 */
static uint32_t ta_gpu_grade = 1;               /* lv_therm_gpu_grade=0: under the line 300 MHz, as before */
static uint32_t ta_gpu_top_mw = 1200;           /* lv_therm_gpu_top_mw: what the GPU takes at its top clock */
''', 1), (
    '''	uint32_t hot = ta_gpu_mw < ta_gpu_min_mw;
	static uint32_t was_hot;
	if (hot != was_hot) {
		IOLog("LV THERMAL: iOS GPU target %u mW (the line %u): %s%s\\n", ta_gpu_mw, ta_gpu_min_mw,
		    hot ? "GPU held at 300 MHz" : "GPU free again", ta_mode == 1 ? "" : " - not followed (lv_therm_ios)");
		was_hot = hot;
		if (ta_mode == 1) {
			lv_gpu_ios_hot = hot;
		}
	}
''',
    '''	/* (mk_gpugrade.py) the target against what this GPU takes at its top clock; a lower clock takes its share */
	const uint32_t line = ta_gpu_grade ? ta_gpu_top_mw : ta_gpu_min_mw;
	uint32_t hot = ta_gpu_mw < line;
	static uint32_t was_hot;
	if (ta_gpu_grade && ta_mode == 1) {
		const uint32_t pm = hot ? (uint32_t)((uint64_t)ta_gpu_mw * 1000 / line) : 1000;
		lv_gpu_ios_pm = pm == 0 ? 1 : pm;
	}
	if (hot != was_hot) {
		IOLog("LV THERMAL: iOS GPU target %u mW (the line %u): %s%s\\n", ta_gpu_mw, line,
		    !hot ? "GPU free again" : ta_gpu_grade ? "the GPU's top clock follows it" : "GPU held at 300 MHz",
		    ta_mode == 1 ? "" : " - not followed (lv_therm_ios)");
		was_hot = hot;
		if (ta_mode == 1 && !ta_gpu_grade) {
			lv_gpu_ios_hot = hot;
		}
	}
''', 1), (
    '''	(void)PE_parse_boot_argn("lv_therm_gpu_mw", &ta_gpu_min_mw, sizeof(ta_gpu_min_mw));
''',
    '''	(void)PE_parse_boot_argn("lv_therm_gpu_mw", &ta_gpu_min_mw, sizeof(ta_gpu_min_mw));
	(void)PE_parse_boot_argn("lv_therm_gpu_grade", &ta_gpu_grade, sizeof(ta_gpu_grade));    /* (mk_gpugrade.py) */
	(void)PE_parse_boot_argn("lv_therm_gpu_top_mw", &ta_gpu_top_mw, sizeof(ta_gpu_top_mw));
''', 1),
])
print('mk_gpugrade: ok')
