"""lavender: the Silver cores' clock on a TOPAZ_4K kernel (patch 1202, PLAN S2; boot-arg lv_silver_l).

The shim leaves the Silver PLL at L 72 (1382.4 MHz), on PM660 S1 at 872 mV. This chip's stock voltages for
the Silver cluster (open-loop fuses rows 65/67/71 via the sdm660 cprh-kbss layout + the DT's
qcom,cpr-open-loop-voltage-fuse-adjustment; the same reading gives the known Gold values): 633.6 MHz 610 mV,
902.4 668, 1113.6 695, 1401.6 777, (1536 ~815, 1747.2 ~873 interpolated), 1843.2 900 mV. So 1747.2 MHz
(L 91) is within the 872 mV the rail already has; 1843.2 would need 900 mV, the array power mux on APC and
mem-acc level 3 (registers not known for Silver): not done here.

With TOPAZ_4K only (on a 16K kernel the Silver cluster is powered off: its clock registers must not be
touched). Same sequence as the Gold clock (gold_set_how): the cluster's RCG (0x17911000, as Gold's at
0x17811000; its PLL is source 5 there, Gold's 3) to XO, PLL off, L, on, wait for lock, back to the PLL. lv_silver_l=0 leaves it alone;
default 91 (1747.2 MHz); the RCG is only touched when it reads as running from a PLL (source 3 or 5).

usage: python mk_silverclock.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


lm = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(lm, '''/* 0 = set; -1 = bad L or not mapped; -2 = the PLL did not lock (the cores stay on GPLL0, 600 MHz) */
static uint32_t gold_want;''', '''#if defined(TOPAZ_4K)
/*
 * lavender (mk_silverclock.py): the Silver cluster's clock, as gold_set_how() does it for Gold. RCG at
 * 0x17911000 (+0x50 cmd, +0x54 cfg, source 3 = PLL, 4 = GPLL0), PLL at 0x17916000.
 */
#define SILVER_RCG_PA       0x17911000ull
static void
silver_set(uint32_t l)
{
	volatile uint32_t *rcg = (volatile uint32_t *)ml_io_map(SILVER_RCG_PA, 0x1000);
	if (rcg == NULL || pll_silver == NULL || l < 58 || l > 96) {
		IOLog("LV SILVER: L %u not set (no mapping or out of 58..96)\\n", l);
		return;
	}
	uint32_t cfg = rcg[0x54 / 4], was = pll_silver[1] & 0xffff, src = (cfg >> 8) & 7;
	/* Gold's RCG takes its PLL as source 3, Silver's as 5 (run k8d: cfg 0x501 at 1382 MHz) */
	if (src != 3 && src != 5) {
		IOLog("LV SILVER: rcg cfg %#x is not on the PLL: left alone (L %u)\\n", cfg, was);
		return;
	}
	rcg[0x54 / 4] = (cfg & ~0x71fu) | 1u;                    /* XO (source 0) while the PLL relocks */
	__asm__ volatile ("dsb sy" ::: "memory");
	rcg[0x50 / 4] = 3;
	__asm__ volatile ("dsb sy" ::: "memory");
	for (int n = 0; (rcg[0x50 / 4] & 1) && n < 100000; n++) {
	}
	pll_silver[0] = 0;
	__asm__ volatile ("dsb sy" ::: "memory");
	pll_silver[1] = l;
	__asm__ volatile ("dsb sy" ::: "memory");
	pll_silver[0] = 2;
	__asm__ volatile ("dsb sy" ::: "memory");
	IODelay(1000);
	pll_silver[0] = 6;
	__asm__ volatile ("dsb sy" ::: "memory");
	IODelay(1000);
	pll_silver[0] = 7;
	__asm__ volatile ("dsb sy" ::: "memory");
	for (int n = 0; !(pll_silver[0x2c / 4] & (1u << 16)) && n < 100000; n++) {
	}
	bool locked = (pll_silver[0x2c / 4] & (1u << 16)) != 0;
	if (locked) {
		rcg[0x54 / 4] = (rcg[0x54 / 4] & ~0x71fu) | (src << 8) | 1u;
		__asm__ volatile ("dsb sy" ::: "memory");
		rcg[0x50 / 4] = 3;
		__asm__ volatile ("dsb sy" ::: "memory");
		for (int n = 0; (rcg[0x50 / 4] & 1) && n < 100000; n++) {
		}
	}
	IOLog("LV SILVER: L %u -> %u (%u MHz): %s, rcg cfg %#x\\n", was, l, l * 192 / 10,
	    locked ? "set" : "PLL DID NOT LOCK, Silver left on XO (19.2 MHz)", rcg[0x54 / 4]);
}
#endif

/* 0 = set; -1 = bad L or not mapped; -2 = the PLL did not lock (the cores stay on GPLL0, 600 MHz) */
static uint32_t gold_want;''')
patch(lm, '''	uint32_t gold_l = 0;
	if (PE_parse_boot_argn("lv_gold_l", &gold_l, sizeof(gold_l)) && gold_l != 0) {''', '''#if defined(TOPAZ_4K)
	{
		uint32_t silver_l = 91;                 /* 1747.2 MHz: inside the 872 mV S1 has (mk_silverclock.py) */
		(void)PE_parse_boot_argn("lv_silver_l", &silver_l, sizeof(silver_l));
		if (silver_l != 0) {
			silver_set(silver_l);
		}
	}
#endif
	uint32_t gold_l = 0;
	if (PE_parse_boot_argn("lv_gold_l", &gold_l, sizeof(gold_l)) && gold_l != 0) {''')
print('ok')
