r"""lavender: the Venus core clock follows the encode load (patch 1434).

The core clock was fixed at 133 MHz (GPLL0 / 4.5, Linux's lowest level). That decodes 1080p in time, but the
encoder needs ~52 ms for a 1080p frame there: a 30 fps Camera recording fell behind. At 300 MHz (GPLL0 / 2) a frame
takes ~23 ms.

Like Linux's venus driver (clock from the sessions' load), the core clock is set from the open encode sessions'
pixel rate (width x height x fps): above lv_venus_enc_px (default 24 Mpx/s, ~60 % of what 133 MHz encodes) it runs
at lv_venus_rcg_hi (default 0x503 = 300 MHz; 0 = never raise), else at lv_venus_rcg (default 0x508 = 133 MHz). It is
set when an encode session goes live and after one ends; decode keeps the low clock.

usage: python mk_venusclk.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderVenus.cpp'
s = open(path, newline='').read()


def rep(old, new, count=1):
    global s
    assert s.count(old) == count, (s.count(old), old[:80])
    s = s.replace(old, new)


# the clock root setter, used at power-on and by the load
rep('''static bool
power_on(void)
{''', '''/* lavender (mk_venusclk.py): the core clock root's configuration (source + divider); 0 = leave it */
static uint32_t s_rcg_lo = 0x508;       /* lv_venus_rcg: GPLL0 / 4.5 = 133 MHz, Linux's lowest; 0 = the boot's (XO) */
static uint32_t s_rcg_hi = 0x503;       /* lv_venus_rcg_hi: GPLL0 / 2 = 300 MHz for encoding; 0 = never raise */
static uint32_t s_rcg_now;

static void
core_clock(uint32_t cfg, const char *why)
{
	if (cfg == 0 || cfg == s_rcg_now) {
		return;
	}
	wr(mmcc, VIDEO_CORE_RCG + 4, cfg);
	wr(mmcc, VIDEO_CORE_RCG, rd(mmcc, VIDEO_CORE_RCG) | 1u);           /* UPDATE */
	for (int i = 0; i < 500 && (rd(mmcc, VIDEO_CORE_RCG) & 1u); i++) {
		IODelay(1);
	}
	s_rcg_now = cfg;
	LOG("core clock root cfg %#x (cmd %#x): %s", rd(mmcc, VIDEO_CORE_RCG + 4), rd(mmcc, VIDEO_CORE_RCG), why);
}

static bool
power_on(void)
{''')
rep('''	uint32_t cfg = 0x508;   /* GPLL0 / 4.5 = 133 MHz, Linux's lowest; 0 = leave the boot's (XO) */
	PE_parse_boot_argn("lv_venus_rcg", &cfg, sizeof(cfg));
	if (cfg != 0) {
		wr(mmcc, VIDEO_CORE_RCG + 4, cfg);
		wr(mmcc, VIDEO_CORE_RCG, rd(mmcc, VIDEO_CORE_RCG) | 1u);           /* UPDATE */
		for (int i = 0; i < 500 && (rd(mmcc, VIDEO_CORE_RCG) & 1u); i++) {
			IODelay(1);
		}
		LOG("core clock root cfg %#x (cmd %#x)", rd(mmcc, VIDEO_CORE_RCG + 4), rd(mmcc, VIDEO_CORE_RCG));
	}''', '''	PE_parse_boot_argn("lv_venus_rcg", &s_rcg_lo, sizeof(s_rcg_lo));
	PE_parse_boot_argn("lv_venus_rcg_hi", &s_rcg_hi, sizeof(s_rcg_hi));
	s_rcg_now = 0;
	core_clock(s_rcg_lo, "power on");''')

# the encode load -> the clock
rep('''static struct vesess ves[VE_MAXS];''', '''static struct vesess ves[VE_MAXS];

/* lavender (mk_venusclk.py): the core clock from the live encode sessions' pixel rate (lock held) */
static void
ve_clock(void)
{
	static uint32_t lim = 24000000;         /* lv_venus_enc_px: pixels a second the low clock takes */
	static bool read;
	if (!read) {
		read = true;
		PE_parse_boot_argn("lv_venus_enc_px", &lim, sizeof(lim));
	}
	uint64_t px = 0;
	for (unsigned k = 0; k < VE_MAXS; k++) {
		if (ves[k].used && ves[k].live) {
			px += (uint64_t)ves[k].w * ves[k].h * ves[k].fps;
		}
	}
	bool hi = s_rcg_hi != 0 && px > lim;
	char why[64];
	snprintf(why, sizeof(why), "encode load %llu px/s", px);
	core_clock(hi ? s_rcg_hi : s_rcg_lo, why);
}''')
rep('''	e->live = true;''', '''	e->live = true;
	ve_clock();                             /* (mk_venusclk.py) */''')
rep('''		e->live = false;
		s_live--;''', '''		e->live = false;
		s_live--;
		ve_clock();                     /* (mk_venusclk.py) */''')
open(path, 'w', newline='').write(s)
