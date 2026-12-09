"""lavender: with the display off the GPU's votes for the CX rail go down (patch 1347).

The GPU sits on CX (PM660L S3). For the governor's top clock the kernel votes the rail up once, at the GPU's
start ("smpb" 3 and "rwcx" 0 at level 0x180), and GPU PLL0 runs at 2 x the top clock from then on. With the
display off the DRAM vote drops (mk_ddrscreen.py) and nothing but these votes holds CX at its top: idle,
screen off, 617 mW with the GPU fixed at 300 MHz and no vote up (run sg1) against 645-665.

Now the governor's loop follows the display (lavender_ddr_screen): off = the clock to 300 MHz and held there,
GPU PLL0 stopped, both votes to lv_gpu_off_lvl (0x100: CX goes 860 -> 784 mV, what it had before the kernel
voted at all, run gr1; stock's level for 370 MHz and below is 0x80, not tried); on = votes back up,
3 ms, PLL0 locked again, then the governor as before (within one of its periods, 50 ms). CX's set point
(PM660L S3, read only) is logged at every display change and a second after the votes went down.
If CX then reads below lv_gpu_cx_min (780 mV; 784 is what it had before the kernel voted at all), the votes go
one level up and it is read again. lv_gpu_off: bit 0 the votes, bit 1 the PLL (default 3; 0 = as before).

usage: python mk_gpurail.py XNU_TREE   (after mk_iomap.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''
static bool lv_gpu_pll_ok;''', '''
/* lavender (mk_gpurail.py): the display is off (lavender_ddr_screen) -> the governor takes the CX votes down */
static volatile uint32_t lv_gpu_scr_off;
static uint32_t lv_gpu_off = 3, lv_gpu_off_lvl = 0x100, lv_gpu_boot_lvl, lv_gpu_cx_min = 780;
static bool lv_gpu_rail_low, lv_gpu_pll_stopped;
static bool lv_gpu_pll_ok;''')

sub('''	PE_parse_boot_argn("lv_gfx_lvl", &lvl, sizeof(lvl));
''', '''	PE_parse_boot_argn("lv_gfx_lvl", &lvl, sizeof(lvl));
	lv_gpu_boot_lvl = lvl;                  /* (mk_gpurail.py) */
''')

sub('''
volatile uint32_t lv_gpu_hot;
''', '''
volatile uint32_t lv_gpu_hot;

/* ---- lavender (mk_gpurail.py) ---- */
extern "C" int lv_pmic_byte(int write, unsigned addr, uint8_t *val);    /* bsd/dev/sweet_usb.c */

/* CX's set point: PM660L S3 (the RPM's regulator: read only), mV; 0 = unreadable */
static uint32_t
lv_cx_mv(void)
{
	uint8_t lo = 0, hi = 0;

	if (lv_pmic_byte(0, 0x31a40, &lo) != 0 || lv_pmic_byte(0, 0x31a41, &hi) != 0) {
		return 0;
	}
	return ((uint32_t)hi << 8) | lo;
}

/* the clock is at 300 MHz (GPLL0) and stays there while the votes are down */
static void
lv_gpu_rail(bool up)
{
	uint32_t lvl = up ? lv_gpu_boot_lvl : lv_gpu_off_lvl, sets = 3, before = lv_cx_mv();
	bool ok = true;

	PE_parse_boot_argn("lv_cx_sets", &sets, sizeof(sets));
	if (!up && (lv_gpu_off & 2) && lv_gpu_pll_ok) {
		uint32_t mode = lv_r(lv_gpucc, 0);
		lv_w(lv_gpucc, 0, mode & ~1u);          /* output off */
		IODelay(2);
		lv_w(lv_gpucc, 0, mode & ~7u);          /* bypassed, in reset */
		lv_gpu_pll_ok = false;
		lv_gpu_pll_stopped = true;
	}
	if (lv_gpu_off & 1) {
		ok &= topaz_rpm_write(0, 0x62706d73u /* smpb */, 3, 0x6c766c76u /* vlvl */, lvl);
		if (sets & 2) {
			ok &= topaz_rpm_write(1, 0x78637772u /* rwcx */, 0, 0x6c766c76u, lvl);
		}
		if (sets & 1) {
			ok &= topaz_rpm_write(0, 0x78637772u, 0, 0x6c766c76u, lvl);
		}
		if (up) {
			IODelay(3000);                  /* the rail settles before the clock may go up */
		}
	}
	if (up && lv_gpu_pll_stopped) {
		lv_gpu_pll_ok = lv_gpu_pll(0, lv_gpu_hi_mhz);
		lv_gpu_pll_stopped = false;
	}
	lv_gpu_rail_low = !up;
	LOG("LVGPU display %s: CX votes %#x %s%s, CX %u -> %u mV", up ? "on" : "off", lvl, ok ? "acked" : "FAILED",
	    (lv_gpu_off & 2) ? (up ? (lv_gpu_pll_ok ? ", PLL0 on" : ", PLL0 NOT locked (top clock 600)") : ", PLL0 off") : "",
	    before, lv_cx_mv());
}
''')

sub('''		IOSleep(period);
		if (lv_gpu_safe && lv_gpu_pll_ok && lv_gpu_hi_mhz > 588) {''', '''		IOSleep(period);
		/* mk_gpurail.py: one look at the display a round; the clock goes up only with the votes up */
		const bool scr_off = lv_gpu_off != 0 && lv_gpu_boot_lvl >= 0x180 && lv_gpu_scr_off != 0;
		if (scr_off && !lv_gpu_rail_low) {
			if (high) {
				lv_gpu_clock(false);
				high = false;
				downs++;
			} else if (++off_rounds >= 2) {
				lv_gpu_rail(false);
				off_rounds = 0;
			}
		} else if (!scr_off) {
			off_rounds = 0;
			if (lv_gpu_rail_low) {
				lv_gpu_rail(true);
			}
		} else if (off_rounds < 1000 && ++off_rounds == 1000 / period) {
			/* never below what CX had before the kernel voted at all (784 mV): one level up and look again */
			uint32_t mv = lv_cx_mv();
			LOG("LVGPU display off: CX at %u mV a second later (votes %#x)", mv, lv_gpu_off_lvl);
			if (mv != 0 && mv < lv_gpu_cx_min && lv_gpu_off_lvl + 0x40 <= lv_gpu_boot_lvl) {
				lv_gpu_off_lvl += 0x40;
				lv_gpu_rail(false);
				off_rounds = 0;
			}
		}
		if (lv_gpu_safe && lv_gpu_pll_ok && lv_gpu_hi_mhz > 588) {''')

sub('''	bool high = false;
	uint64_t was = 0, t0 = 0, said = 0, at_high = 0, span = 0;
''', '''	bool high = false;
	uint32_t off_rounds = 0;                /* (mk_gpurail.py) */
	uint64_t was = 0, t0 = 0, said = 0, at_high = 0, span = 0;
	PE_parse_boot_argn("lv_gpu_off", &lv_gpu_off, sizeof(lv_gpu_off));
	PE_parse_boot_argn("lv_gpu_off_lvl", &lv_gpu_off_lvl, sizeof(lv_gpu_off_lvl));
	PE_parse_boot_argn("lv_gpu_cx_min", &lv_gpu_cx_min, sizeof(lv_gpu_cx_min));
''')

sub('''			if (lv_gpu_hot) {
				want = false;''', '''			if (lv_gpu_hot || scr_off) {
				want = false;''')

sub('''	uint32_t khz = 0, off_khz = 200000;
	PE_parse_boot_argn("lv_ddr_khz", &khz, sizeof(khz));
''', '''	uint32_t khz = 0, off_khz = 200000;
	lv_gpu_scr_off = on ? 0 : 1;            /* (mk_gpurail.py: the GPU governor's loop does the rest) */
	PE_parse_boot_argn("lv_ddr_khz", &khz, sizeof(khz));
''')

sub('''	LOG("LVDDR screen %s: %u kHz -> %s", on ? "on" : "off", want, ok ? "acked" : "FAILED");''',
    '''	LOG("LVDDR screen %s: %u kHz -> %s, CX %u mV", on ? "on" : "off", want, ok ? "acked" : "FAILED", lv_cx_mv());''')

open(p, 'w', newline='\n').write(s)
print('mk_gpurail: ok')
