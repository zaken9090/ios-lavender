"""lavender: the GPU's rail votes follow its clock (patch 1221; boot-arg lv_gpu_rail_dyn=0: as before).

Since mk_gpudvfs.py the governor moves gfx3d between 300 MHz and the top clock (647), but the votes for
the GX rail (RPM smpb 3) and CX (rwcx 0) stay at level 0x180 (the top clock's corner) the whole time,
also when the GPU sits at 300 - the clock that ran for weeks on level 0x80 (SVS, gfx corner 3) before.
MIUI's governor moves the rail with the clock. Now: before a step up the votes go to 0x180 and the rail
settles (lv_gpu_rail_us, 3000) before the clock goes up; once the clock has stayed at 300 for
lv_gpu_rail_hold_ms (1000), the votes go back to lv_gpu_rail_lo (0x80). The vlvl key only, never "uv" /
"corn". A vote that fails: the rail stays up and the dynamic votes stop for the boot. The governor's
per-second line tells the share of time at the low level and the PM660L S3 set point (read only).

usage: python mk_gpurail.py XNU_TREE   (after mk_smmuarena.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static void
lv_gpu_dvfs_loop(void)
{''', '''/* lavender (mk_gpurail.py): GX (smpb 3) and CX (rwcx 0) votes at level lvl, in the sets lv_cx_sets names */
extern "C" int lv_pmic_byte(int write, unsigned addr, uint8_t *val);   /* bsd/dev/sweet_usb.c (read only here) */
static uint32_t lv_cx_sets_now = 3;

static bool
lv_gpu_rail_vote(uint32_t lvl)
{
	bool ok = topaz_rpm_write(0, 0x62706d73u /* smpb */, 3, 0x6c766c76u /* vlvl */, lvl);
	if (lv_cx_sets_now & 2) {
		ok &= topaz_rpm_write(1, 0x78637772u /* rwcx */, 0, 0x6c766c76u /* vlvl */, lvl);
	}
	if (lv_cx_sets_now & 1) {
		ok &= topaz_rpm_write(0, 0x78637772u /* rwcx */, 0, 0x6c766c76u /* vlvl */, lvl);
	}
	return ok;
}

/* PM660L (SID 3) S3 set point in mV, 0 = unreadable */
static uint32_t
lv_gpu_rail_mv(void)
{
	uint8_t lo = 0, hi = 0;
	if (lv_pmic_byte(0, (3u << 16) | 0x1a40, &lo) != 0 || lv_pmic_byte(0, (3u << 16) | 0x1a41, &hi) != 0) {
		return 0;
	}
	return ((uint32_t)hi << 8) | lo;
}

static void
lv_gpu_dvfs_loop(void)
{
	uint32_t rail_dyn = 1, rail_lo = 0x80, rail_us = 3000, rail_hold = 1000;
	PE_parse_boot_argn("lv_gpu_rail_dyn", &rail_dyn, sizeof(rail_dyn));
	PE_parse_boot_argn("lv_gpu_rail_lo", &rail_lo, sizeof(rail_lo));
	PE_parse_boot_argn("lv_gpu_rail_us", &rail_us, sizeof(rail_us));
	PE_parse_boot_argn("lv_gpu_rail_hold_ms", &rail_hold, sizeof(rail_hold));
	PE_parse_boot_argn("lv_cx_sets", &lv_cx_sets_now, sizeof(lv_cx_sets_now));
	if (rail_lo < 0x80 || rail_lo > 0x180) {
		rail_lo = 0x80;                 /* never below the 300 MHz corner */
	}
	bool rail_high = true;                  /* (the start votes 0x180) */
	uint64_t low_since = 0, rail_low_ns = 0;
	uint32_t rail_mv = 0;''')
sub('''			if (want != high) {
				lv_gpu_clock(want);
				high = want;
				ups += want;
				downs += !want;
			}''', '''			if (want != high) {
				if (want && rail_dyn && !rail_high) {
					/* mk_gpurail.py: the rail up first, settled, then the clock */
					if (!lv_gpu_rail_vote(0x180)) {
						rail_dyn = 0;
						LOG("LVDVFS rail: vote 0x180 FAILED, dynamic rail off");
					}
					rail_high = true;
					IODelay(rail_us);
				}
				lv_gpu_clock(want);
				high = want;
				ups += want;
				downs += !want;
				low_since = want ? 0 : now;
			}
			if (!high && low_since == 0) {
				low_since = now;        /* (the governor starts at 300 with the rail up) */
			}
			if (rail_dyn && rail_high && !high && now - low_since >= rail_hold * 1000000ull) {
				if (lv_gpu_rail_vote(rail_lo)) {
					rail_high = false;
				} else {
					rail_dyn = 0;
					(void)lv_gpu_rail_vote(0x180);
					LOG("LVDVFS rail: vote %#x FAILED, dynamic rail off", rail_lo);
				}
			}
			rail_low_ns += rail_high ? 0 : ns;''')
sub('''				LOG("LVDVFS: %u ups, %u downs, %llu %% of the time at %u MHz%s", ups, downs, at_high * 100 / span,
				    lv_gpu_pll_ok ? lv_gpu_hi_mhz : 600, lv_gpu_hot ? " (hot: held at 300)" : "");''', '''				rail_mv = lv_gpu_rail_mv();
				LOG("LVDVFS: %u ups, %u downs, %llu %% of the time at %u MHz%s; rail low %llu %%, S3 %u mV", ups, downs,
				    at_high * 100 / span, lv_gpu_pll_ok ? lv_gpu_hi_mhz : 600, lv_gpu_hot ? " (hot: held at 300)" : "",
				    rail_low_ns * 100 / span, rail_mv);
				rail_low_ns = 0;''')
open(p, 'w', newline='\n').write(s)
print('ok')
