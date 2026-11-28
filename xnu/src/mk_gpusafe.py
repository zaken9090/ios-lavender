"""lavender: after a GPU hang with clock gating on, the safe GPU set-up for the rest of the boot (patch 1182).

647 MHz with gating on for all groups but TP (1179) ran 12 boots without a hang, but in pg3 the GPU hung
at start-up (RBBM_STATUS 800001c1, the gating-hang signature) and again after each of 20 recoveries
(14 fps; temperature and battery as in clean boots). Gating off at 300 <-> 588 MHz ran clean for many boots
(1177). So on the first recovery while gating is on, the kernel falls back to that for the rest of the
boot: gating off (a5_hw_init, which the recovery runs again) and the governor's top clock 588 MHz (GPU
PLL0 locked again at 2 x 588 while the clock is on GPLL0 / 2). A log line says so:
  LVGPU safe: GPU hang with clock gating on: gating off, top clock 588 MHz from now on
lv_gpu_safe=0: no fallback (tests).

usage: python mk_gpusafe.py XNU_TREE   (after mk_profthreads.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rpm = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(rpm, '''static inline void g_w(uint32_t reg, uint32_t v) { lv_w(lv_gpu, reg * 4, v); }
''', '''static inline void g_w(uint32_t reg, uint32_t v) { lv_w(lv_gpu, reg * 4, v); }

/* lavender (mk_gpusafe.py): gating was set on by a5_hw_init; after a hang with it on, the safe set-up */
extern "C" volatile uint32_t lv_gpu_gated, lv_gpu_safe;
volatile uint32_t lv_gpu_gated, lv_gpu_safe;
''')
patch(rpm, '''	uint32_t hwcg = 1;
	PE_parse_boot_argn("gpu_hwcg", &hwcg, sizeof(hwcg));
	if (hwcg != 0) {''', '''	uint32_t hwcg = 1;
	PE_parse_boot_argn("gpu_hwcg", &hwcg, sizeof(hwcg));
	if (lv_gpu_safe) {
		hwcg = 0;                       /* mk_gpusafe.py: after a hang with gating on */
	}
	lv_gpu_gated = hwcg != 0;
	if (hwcg != 0) {''')
patch(rpm, '''	for (;;) {
		IOSleep(period);
		uint32_t hi = g_r(0x3b1), lo = g_r(0x3b0);''', '''	for (;;) {
		IOSleep(period);
		if (lv_gpu_safe && lv_gpu_pll_ok && lv_gpu_hi_mhz > 588) {
			/* mk_gpusafe.py: down to GPLL0 / 2, PLL0 again at 2 x 588, then the governor as before */
			if (high) {
				lv_gpu_clock(false);
				high = false;
			}
			lv_gpu_hi_mhz = 588;
			lv_gpu_pll_ok = lv_gpu_pll(0, 588);
			LOG("LVGPU safe: top clock now %u MHz (%s)", lv_gpu_pll_ok ? 588 : 600, lv_gpu_pll_ok ? "GPU PLL0" : "GPLL0");
		}
		uint32_t hi = g_r(0x3b1), lo = g_r(0x3b0);''')
adr = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
patch(adr, '''bool
redwood_gpu_recover(void)
{
	bool ok;

	if (!ready) {
		return false;
	}''', '''extern "C" volatile uint32_t lv_gpu_gated, lv_gpu_safe;      /* TopazRpm.cpp (mk_gpusafe.py) */

bool
redwood_gpu_recover(void)
{
	bool ok;

	if (!ready) {
		return false;
	}
	if (lv_gpu_gated && !lv_gpu_safe) {
		uint32_t on = 1;
		PE_parse_boot_argn("lv_gpu_safe", &on, sizeof(on));
		if (on != 0) {
			lv_gpu_safe = 1;
			IOLog("LVGPU safe: GPU hang with clock gating on: gating off, top clock 588 MHz from now on\\n");
		}
	}''')
print('ok')
