"""lavender: no Q6SS register reads once the modem's Q6 runs (patch 1212).

After the PBL reports success the Q6's own registers (QDSP6SS XO / PWR_CTL / RESET) are no longer the
application CPU's to read: the read ends with a bus error. A Gold core (A73) takes it as an asynchronous
SError, which lv_serror=1 records ("TopazModem: SError x2 (summary)" in every boot, the values read as 0);
a Silver core (A53) takes it as a synchronous external abort: "Kernel data abort" in topaz_modem_thread
(mixed phase C, lv_mix_kpref=2 puts the modem thread on Silver; runs mc7, st2, st3 - found with the stall
watchdog, xnu 1211). The "Q6 started" line now gives the values read before the core was released.

usage: python mk_q6started.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


m = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
patch(m, '''	LOG("Q6 powered (PWR_CTL %#x RESET %#x), releasing the core", mss_rd(mss_q6, 0x30), mss_rd(mss_q6, 0x14));
''', '''	uint32_t q6_xo = mss_rd(mss_q6, 0x38), q6_pwr = mss_rd(mss_q6, 0x30), q6_rst = mss_rd(mss_q6, 0x14);
	LOG("Q6 powered (PWR_CTL %#x RESET %#x), releasing the core", q6_pwr, q6_rst);
''')
patch(m, '''	LOG("Q6 started: xo %#x bhs %u PWR_CTL %#x RESET %#x; PBL status %d (1 = success)", mss_rd(mss_q6, 0x38), bhs,
	    mss_rd(mss_q6, 0x30), mss_rd(mss_q6, 0x14), pbl);
''', '''	/* lavender (mk_q6started.py): the Q6SS registers are not read once the core runs (bus error: SError on
	 * Gold, a synchronous abort on Silver); these are the values from before the release */
	LOG("Q6 started: xo %#x bhs %u PWR_CTL %#x RESET %#x (before the release); PBL status %d (1 = success)", q6_xo, bhs,
	    q6_pwr, q6_rst & ~1u, pbl);
''')
print('ok')
