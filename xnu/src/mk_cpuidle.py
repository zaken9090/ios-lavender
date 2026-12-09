"""lavender DIAG: an idle core can ask the firmware for a low-power standby state instead of a plain WFI (patch 1344).

First tried as 1266 on 2026-12-06 and removed (400 mA against 382 with WFI): the modem, audio and USB threads
woke the cores 1000 times a second then. Back for a second measurement now that they wait for interrupts
(1340, 1341). Off by default.

cpu_idle() ends in WFI: the core is clock gated, its power and the L2's stay on. The SDM660 firmware (PSCI 1.0,
extended power_state format) offers deeper states through CPU_SUSPEND; the stock Android lpm-levels table
(dtb5) names them: per core 1 = wfi, 2 = retention, 3 = power collapse (bits 0-3); L2 1 wfi, 2 dynamic
retention, 3 retention, 4 power collapse (bits 4-7); bit 30 = the state loses the core's context; bits 24-27 =
the highest level the request covers. Only standby states (bit 30 clear: the core keeps its registers and returns
from the SMC on its wake-up interrupt) are used here; power-down states are refused and fall back to WFI.

boot-arg lv_cpuidle = the power_state (default 0 = WFI as before; 2 = core retention), lv_cpuidle_us = only
when the core's next timer is at least so far away (20000; the way through the firmware costs ~0.2 ms). Over USB
"lv:idle [VALUE [US]]" sets it at run time (A/B in one boot) and prints the PSCI version, CPU_SUSPEND features and
per-core counts of suspends and refusals; a refused request falls back to WFI and keeps its return code.

usage: python mk_cpuidle.py XNU_TREE   (after mk_idledef.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


c = f'{tree}/osfmk/arm64/cpu.c'
patch(c, '''TUNABLE(unsigned int, lv_idle_flush, "lv_idle_flush", 0);''', '''TUNABLE(unsigned int, lv_idle_flush, "lv_idle_flush", 0);
#if defined(SWEET)
/*
 * lavender (mk_cpuidle.py): idle through PSCI CPU_SUSPEND. lv_cpuidle = the power_state (0 = WFI); only standby
 * states (bit 30 clear) - a power-down request is not made. lv:idle over USB changes it and reads the counts.
 */
uint32_t lv_cpuidle;
uint32_t lv_cpuidle_us = 20000;         /* only when this core's next timer is at least so far away */
uint64_t lv_cpuidle_n[4][8];            /* per core: [0] suspends that returned 0, [1] refused (then WFI),
                                         * [2] timer too near (WFI), [3] ticks spent in the suspends */
int32_t lv_cpuidle_rc;

static inline void
lv_cpuidle_enter(void)
{
	uint32_t st = os_atomic_load(&lv_cpuidle, relaxed);
	if (st == 0 || (st & (1u << 30)) != 0) {
		__builtin_arm_wfi();
		return;
	}
	/*
	 * The firmware's way in and out costs ~0.2 ms of running core (run ci1: 880 entries a second raised
	 * the cores' busy share from 1.5 to 6.7 %), so only for a sleep the timers promise to be long.
	 */
	unsigned int n = (unsigned int)cpu_number() & 7;
	uint64_t t0 = mach_absolute_time(), pop = getCpuDatap()->rtcPop;
	if (pop <= t0 || pop - t0 < (uint64_t)os_atomic_load(&lv_cpuidle_us, relaxed) * 192 / 10) {      /* (19.2 MHz ticks) */
		lv_cpuidle_n[2][n]++;
		__builtin_arm_wfi();
		return;
	}
	register uint64_t x0 __asm__("x0") = 0xC4000001ULL;     /* CPU_SUSPEND (SMC64) */
	register uint64_t x1 __asm__("x1") = st;
	register uint64_t x2 __asm__("x2") = 0;
	register uint64_t x3 __asm__("x3") = 0;
	__asm__ volatile ("smc #0" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3) : :
	    "x4", "x5", "x6", "x7", "x8", "x9", "x10", "x11", "x12", "x13",
	    "x14", "x15", "x16", "x17", "cc", "memory");
	if ((int32_t)x0 != 0) {
		lv_cpuidle_n[1][n]++;
		lv_cpuidle_rc = (int32_t)x0;
		__builtin_arm_wfi();
	} else {
		lv_cpuidle_n[0][n]++;
		lv_cpuidle_n[3][n] += mach_absolute_time() - t0;
	}
}
#endif''')
patch(c, '''#if HAS_RETENTION_STATE
		arm64_retention_wfi();
#else
		__builtin_arm_wfi();
#endif''', '''#if HAS_RETENTION_STATE
		arm64_retention_wfi();
#elif defined(SWEET)
		lv_cpuidle_enter();             /* lavender: mk_cpuidle.py */
#else
		__builtin_arm_wfi();
#endif''')
patch(c, '''		ResetHandlerData.assist_reset_handler = 0;''', '''#if defined(SWEET)
		PE_parse_boot_argn("lv_cpuidle", &lv_cpuidle, sizeof(lv_cpuidle));       /* lavender: mk_cpuidle.py */
		PE_parse_boot_argn("lv_cpuidle_us", &lv_cpuidle_us, sizeof(lv_cpuidle_us));
#endif
		ResetHandlerData.assist_reset_handler = 0;''')

U = f'{tree}/bsd/dev/sweet_usb.c'
patch(U, '''/* lavender: lv:peek HEXADDR [N], lv:pmic HEXADDR [N] (xnu/src/mk_metrics.py) */
''', '''/* lavender (mk_cpuidle.py): lv:idle [POWER_STATE] - the idle state and its counts */
extern uint32_t lv_cpuidle;
extern uint32_t lv_cpuidle_us;
extern uint64_t lv_cpuidle_n[4][8];
extern int32_t lv_cpuidle_rc;

static uint64_t
ud_psci(uint64_t fn, uint64_t a1)
{
	register uint64_t x0 __asm__("x0") = fn;
	register uint64_t x1 __asm__("x1") = a1;
	register uint64_t x2 __asm__("x2") = 0;
	register uint64_t x3 __asm__("x3") = 0;
	__asm__ volatile ("smc #0" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3) : :
	    "x4", "x5", "x6", "x7", "x8", "x9", "x10", "x11", "x12", "x13",
	    "x14", "x15", "x16", "x17", "cc", "memory");
	return x0;
}

static void
ud_idle(const char *arg)
{
	while (*arg == ' ') {
		arg++;
	}
	if (*arg != 0) {
		uint32_t v = (uint32_t)strtoul(arg, NULL, 0);
		if ((v & (1u << 30)) != 0) {
			printf("LV IDLE: %#x is a power-down state - not used\\n", v);
		} else {
			*(volatile uint32_t *)&lv_cpuidle = v;
		}
		while (*arg != 0 && *arg != ' ') {
			arg++;
		}
		while (*arg == ' ') {
			arg++;
		}
		if (*arg != 0) {
			*(volatile uint32_t *)&lv_cpuidle_us = (uint32_t)strtoul(arg, NULL, 0);
		}
	}
	printf("LV IDLE: state %#x, timer at least %u us away, psci %#llx, cpu_suspend features %#llx, last refusal %d\\n",
	    lv_cpuidle, lv_cpuidle_us, ud_psci(0x84000000ULL, 0), ud_psci(0x8400000AULL, 0xC4000001ULL), lv_cpuidle_rc);
	for (unsigned int i = 0; i < 8; i++) {
		if (lv_cpuidle_n[0][i] != 0 || lv_cpuidle_n[1][i] != 0 || lv_cpuidle_n[2][i] != 0) {
			printf("LV IDLE: cpu %u suspends %llu (%llu ms in them) refused %llu, timer too near (WFI) %llu\\n", i,
			    lv_cpuidle_n[0][i], lv_cpuidle_n[3][i] / 19200, lv_cpuidle_n[1][i], lv_cpuidle_n[2][i]);
		}
	}
}

/* lavender: lv:peek HEXADDR [N], lv:pmic HEXADDR [N] (xnu/src/mk_metrics.py) */
''')
patch(U, '''	} else if (strncmp(cmd, "lv:chg ", 7) == 0) {''', '''	} else if (strncmp(cmd, "lv:idle", 7) == 0) {
		ud_idle(cmd + 7);               /* (mk_cpuidle.py) */
	} else if (strncmp(cmd, "lv:chg ", 7) == 0) {''')
print('ok')
