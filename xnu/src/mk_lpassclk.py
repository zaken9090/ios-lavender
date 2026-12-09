"""lavender: the LPASS SMMU is touched only after its clock says it runs (patch 1342).

Twice (run iq0 on 2026-12-06, run mj1 on 2026-12-09) the phone reset into the stock system at the first
sound of a boot; both logs end inside the LPASS SMMU set-up (lpass_smmu_dump / lpass_smmu_sid1). The code
set the two GCC votes (0x17D034 the LPASS power domain, 0x17D014 hlos1_vote_lpass_adsp_smmu_clk), slept
5 ms and went on. The line it prints after the 5 ms shows the clock's "off" bit (31) still set in about
half of the boots (runs mi1, lw3: 0x80000001; kt1, pq2: 0x1) - usually the next log lines gave it the
time it needed, sometimes not.

Now the set-up waits (1 ms steps, lv_lpass_wait ms at most, default 500) until bit 31 of the clock's
register is clear, logs how long it took, and leaves the SMMU alone if the clock never came (the next
start of a sound tries again). lv_lpass_wait=0: as before.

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


patch(f'{tree}/iokit/Kernel/arm/TopazAudio.cpp', [('''	LOG("LPASS SMMU: GCC votes after: smmu clk %#x gdsc %#x", gcc[0x14 / 4], gcc[0x34 / 4]);
''', '''	LOG("LPASS SMMU: GCC votes after: smmu clk %#x gdsc %#x", gcc[0x14 / 4], gcc[0x34 / 4]);
	{
		/* lavender (mk_lpassclk.py): bit 31 = the clock is off; a register of the SMMU touched then resets the phone */
		uint32_t max_ms = 500, waited = 5;
		(void)PE_parse_boot_argn("lv_lpass_wait", &max_ms, sizeof(max_ms));
		if (max_ms != 0) {
			while ((gcc[0x14 / 4] >> 31) != 0 && waited < max_ms) {
				IOSleep(1);
				waited++;
			}
			bool on = (gcc[0x14 / 4] >> 31) == 0;
			LOG("LPASS SMMU: clock %s %u ms after the vote (smmu clk %#x gdsc %#x)", on ? "on" : "NOT on", waited,
			    gcc[0x14 / 4], gcc[0x34 / 4]);
			if (!on) {
				LOG("LPASS SMMU: not touched this time (lv_lpass_wait %u)", max_ms);
				return;
			}
		}
	}
''')])
print('mk_lpassclk: ok')
