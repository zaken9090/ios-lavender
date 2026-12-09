"""lavender: an unexpected reset ends in the bootloader, and the SoC's watchdog can make one (patch 1348).

The phone starts iOS only from fastboot. A reset the kernel did not ask for (boot mj1: a fault inside the
firmware) started the stock system instead, and somebody had to bring the phone back to fastboot by hand.
"lv:fastboot" writes the restart reason "bootloader" into the PMIC (PON_SOFT_RB_SPARE) right before its reset;
the bootloader clears it when it reads it. Now the kernel writes it at its start as well (lv_rb_fastboot=0:
not), so any later reset - whoever makes it - ends in fastboot.

A whole-phone hang (all cores stuck, a bus access that never returns: the stall watchdog of mk_stall.py needs
at least one core that still takes its timer) had no way out but the keys. The SoC's watchdog (DT
qcom,wdt@17817000: reset 0x04, enable 0x08, status 0x0c, bark 0x10, bite 0x14, 32768 ticks a second) is
petted by the metrics thread's heartbeat; lv_wdog = seconds without it until the bite (5..120; 0 = the
watchdog is left as found). lv_wdog_test=N: the petting stops N s after the start (a test of the bite).

usage: python mk_hwwdog.py XNU_TREE   (after mk_gpurail.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/dev/sweet_usb.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''void lv_stall_beat_now(void);
void lv_stall_tick(''', '''/* ---- lavender (mk_hwwdog.py): the restart reason set ahead, the SoC's watchdog ---- */
#define LV_WDT_PA       0x17817000u
#define LV_WDT_RST      (0x04 / 4)
#define LV_WDT_EN       (0x08 / 4)
#define LV_WDT_STS      (0x0c / 4)
#define LV_WDT_BARK     (0x10 / 4)
#define LV_WDT_BITE     (0x14 / 4)
static volatile uint32_t *lv_wdt;
static uint32_t lv_wdog_s, lv_wdog_test;

static void
lv_wdog_start(void)
{
	uint32_t rb = 1;

	(void)PE_parse_boot_argn("lv_rb_fastboot", &rb, sizeof(rb));
	(void)PE_parse_boot_argn("lv_wdog", &lv_wdog_s, sizeof(lv_wdog_s));
	(void)PE_parse_boot_argn("lv_wdog_test", &lv_wdog_test, sizeof(lv_wdog_test));
	if (rb) {
		int r = spmi_update(PON_SOFT_RB_SPARE, 0xfe, (uint8_t)(PON_REASON_BOOTLOADER << 1));
		printf("LV WDOG: restart reason bootloader set ahead: %s (%d)\\n", r == 0 ? "done" : "FAILED", r);
	}
	volatile uint32_t *w = (volatile uint32_t *)ml_io_map(LV_WDT_PA, 0x1000);
	if (w == NULL) {
		return;
	}
	printf("LV WDOG: as found: enable %#x status %#x bark %#x bite %#x\\n", w[LV_WDT_EN], w[LV_WDT_STS], w[LV_WDT_BARK],
	    w[LV_WDT_BITE]);
	if (lv_wdog_s < 5 || lv_wdog_s > 120) {
		return;
	}
	w[LV_WDT_EN] = 0;
	__asm__ volatile ("dsb sy" ::: "memory");
	w[LV_WDT_BARK] = (lv_wdog_s - 3) * 32768u;      /* (its interrupt is not taken: only the bite matters) */
	w[LV_WDT_BITE] = lv_wdog_s * 32768u;
	__asm__ volatile ("dsb sy" ::: "memory");
	w[LV_WDT_EN] = 1;
	w[LV_WDT_RST] = 1;
	__asm__ volatile ("dsb sy" ::: "memory");
	lv_wdt = w;
	printf("LV WDOG: on: %u s without the metrics thread's heartbeat -> reset (enable %#x bite %#x)%s\\n", lv_wdog_s,
	    w[LV_WDT_EN], w[LV_WDT_BITE], lv_wdog_test ? " - TEST: the petting stops" : "");
}

static inline void
lv_wdog_pet(uint64_t now)
{
	volatile uint32_t *w = lv_wdt;

	if (w == NULL) {
		return;
	}
	if (lv_wdog_test != 0) {
		uint64_t ns;
		absolutetime_to_nanoseconds(now - lv_stall_boot, &ns);
		if (ns > (uint64_t)lv_wdog_test * NSEC_PER_SEC) {
			return;                 /* lv_wdog_test: the petting stops */
		}
	}
	w[LV_WDT_RST] = 1;
}

void lv_stall_beat_now(void);
void lv_stall_tick(''')

sub('''lv_stall_beat_now(void)
{
	uint64_t now = mach_absolute_time();
''', '''lv_stall_beat_now(void)
{
	uint64_t now = mach_absolute_time();
	lv_wdog_pet(now);                       /* (mk_hwwdog.py) */
''')

sub('''	lv_stall_ps = ml_io_map(PS_HOLD_PA, 0x1000);
''', '''	lv_stall_ps = ml_io_map(PS_HOLD_PA, 0x1000);
	lv_wdog_start();                        /* (mk_hwwdog.py) */
''')

sub('''			ud_rb_stage = 4;
		}
		ud_system_reset();''', '''			ud_rb_stage = 4;
		}
		(void)spmi_update(PON_SOFT_RB_SPARE, 0xfe, 0);  /* (mk_hwwdog.py: this reset is meant to start the installed system) */
		ud_system_reset();''')

open(p, 'w', newline='\n').write(s)
print('mk_hwwdog: ok')
