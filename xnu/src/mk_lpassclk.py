"""lavender: the LPASS SMMU is touched only while its power domain and clock are really on (patch 1342).

Twice (run iq0 on 2026-12-06, run mj1 on 2026-12-09) the phone reset into the stock system at the first
sound of a boot; both logs end inside the LPASS SMMU set-up (lpass_smmu_dump / lpass_smmu_sid1). The code
set bit 0 of two GCC registers (0x17D034 the LPASS power domain, 0x17D014 hlos1_vote_lpass_adsp_smmu_clk),
slept 5 ms and went on. What the logs say:
  - the line printed after the 5 ms shows the clock's "off" bit (31) still set in ~2 % of the boots up to
    2026-12-06 and in ~50 % since 2026-12-08 (1390 logs);
  - with a wait for that bit (runs lc1-lc4) the clock came 5, 5, 6 and 76 ms after the vote, and together
    with the power domain's "on" bit: it ran only once the ADSP itself had woken up (the sensors wake it
    every 100 ms). Bit 0 of 0x17D034 is SW_COLLAPSE, as in every GDSC: 1 = no vote of ours. It was 1 before
    us already, and the code set it once more.

Now, around every access to the SMMU (the dump and the SID 1 entry): bit 0 of 0x17D034 is cleared (our
vote for the domain), the clock is voted, and the code waits (1 ms steps, lv_lpass_wait ms at most,
default 500) until bit 31 of the clock's register is clear; it logs how long that took and leaves the SMMU
alone if the clock never came (the next start of a sound tries again). After the access the domain's vote
is given back (bit 0 = 1), so that the LPASS can power down in idle as before. lv_lpass_wait=0: as before.

usage: python mk_lpassclk.py XNU_TREE   (after mk_idleirq.py)
"""
import sys

tree = sys.argv[1]


def patch(path, subs):
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/TopazAudio.cpp', [('''static void
lpass_smmu_dump(void)
{
	volatile uint32_t *gcc = (volatile uint32_t *)ml_io_map(0x0017D000, 0x1000);
	if (gcc == NULL) {
		LOG("LPASS SMMU: GCC map failed");
		return;
	}
	LOG("LPASS SMMU: GCC votes before: smmu clk %#x gdsc %#x", gcc[0x14 / 4], gcc[0x34 / 4]);
	gcc[0x34 / 4] |= 1;                             /* hlos1_vote_lpass_adsp GDSC */
	gcc[0x14 / 4] |= 1;                             /* hlos1_vote_lpass_adsp_smmu_clk */
	IOSleep(5);
	LOG("LPASS SMMU: GCC votes after: smmu clk %#x gdsc %#x", gcc[0x14 / 4], gcc[0x34 / 4]);
''', '''/* lavender (mk_lpassclk.py): our votes for the SMMU's power domain and clock; true once the clock runs.
 * A register of the SMMU touched without it resets the phone. off: the domain's vote back (the clock's stays). */
static volatile uint32_t *lp_gcc;
static bool
lpass_smmu_clock(bool on)
{
	static uint32_t max_ms = ~0u;
	uint32_t waited = 0;

	if (lp_gcc == NULL) {
		return false;
	}
	if (max_ms == ~0u) {
		max_ms = 500;
		(void)PE_parse_boot_argn("lv_lpass_wait", &max_ms, sizeof(max_ms));
	}
	if (max_ms == 0) {                              /* as before mk_lpassclk.py */
		if (on) {
			lp_gcc[0x34 / 4] |= 1;
			lp_gcc[0x14 / 4] |= 1;
			IOSleep(5);
		}
		return true;
	}
	if (!on) {
		lp_gcc[0x34 / 4] |= 1;                  /* SW_COLLAPSE: no vote of ours */
		return true;
	}
	lp_gcc[0x34 / 4] &= ~1u;                        /* hlos1_vote_lpass_adsp GDSC: our vote */
	lp_gcc[0x14 / 4] |= 1;                          /* hlos1_vote_lpass_adsp_smmu_clk */
	__asm__ volatile ("dsb sy" ::: "memory");
	IODelay(100);
	while ((lp_gcc[0x14 / 4] >> 31) != 0 && waited < max_ms) {
		IOSleep(1);
		waited++;
	}
	on = (lp_gcc[0x14 / 4] >> 31) == 0;
	if (!on || waited != 0) {
		LOG("LPASS SMMU: clock %s %u ms after the votes (smmu clk %#x gdsc %#x)", on ? "on" : "NOT on", waited, lp_gcc[0x14 / 4],
		    lp_gcc[0x34 / 4]);
	}
	return on;
}

static void
lpass_smmu_dump(void)
{
	volatile uint32_t *gcc = (volatile uint32_t *)ml_io_map(0x0017D000, 0x1000);
	if (gcc == NULL) {
		LOG("LPASS SMMU: GCC map failed");
		return;
	}
	lp_gcc = gcc;
	LOG("LPASS SMMU: GCC votes before: smmu clk %#x gdsc %#x", gcc[0x14 / 4], gcc[0x34 / 4]);
	if (!lpass_smmu_clock(true)) {
		LOG("LPASS SMMU: not touched this time (lv_lpass_wait)");
		(void)lpass_smmu_clock(false);
		return;
	}
	LOG("LPASS SMMU: GCC votes after: smmu clk %#x gdsc %#x", gcc[0x14 / 4], gcc[0x34 / 4]);
	struct lp_vote_off {
		~lp_vote_off() { (void)lpass_smmu_clock(false); }
	} lp_off;
'''), ('''static bool
lpass_smmu_sid1(void)
{
	if (lp_smmu == NULL) {
		return false;
	}
''', '''static bool lpass_smmu_sid1_do(void);
static bool
lpass_smmu_sid1(void)
{
	/* lavender (mk_lpassclk.py): with the domain and the clock on, as lpass_smmu_dump() */
	if (lp_smmu == NULL) {
		return false;
	}
	if (!lpass_smmu_clock(true)) {
		LOG("LPASS SMMU: not touched this time (lv_lpass_wait)");
		(void)lpass_smmu_clock(false);
		return false;
	}
	bool ok = lpass_smmu_sid1_do();
	(void)lpass_smmu_clock(false);
	return ok;
}

static bool
lpass_smmu_sid1_do(void)
{
	if (lp_smmu == NULL) {
		return false;
	}
''')])
print('mk_lpassclk: ok')
