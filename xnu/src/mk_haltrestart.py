"""lavender: iOS's own power off and restart reach the PMIC.

reboot(2) - "slide to power off", Settings > General > Shut Down, a restart asked by a daemon - ends in
PEHaltRestart(), which calls the platform's PE_halt_restart. No driver of this port had taken it, so the call
came back with an error and halt_all_cpus() span for ever: the spinner stayed on the panel until the battery
was empty or the user held the power key (a hard reset into the installed system, not the boot loader).

The USB driver, which already resets the phone for lv:fastboot, now takes the call:
- restart: the file systems and the card's cache out, restart reason "bootloader", PS_HOLD type WARM - the same
  as lv:fastboot, because this phone starts iOS from the boot loader;
- power off: the same write-out, then PS_HOLD type SHUTDOWN: the PM660 switches the phone off. The restart
  reason stays "bootloader" for the next power-on.
The restart guard (mk_rebootguard.py) watches both. Other kinds of the call (panic stages, paging off) are
answered as before.

lv_halt=0: as before (no handler); lv_halt=2: a power off ends in the boot loader too (a test without the
phone going dark).

usage: python mk_haltrestart.py XNU_TREE   (after mk_snsrail.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/bsd/dev/sweet_usb.c', [
    ('''#include <pexpert/device_tree.h>
''', '''#include <pexpert/device_tree.h>
#include <IOKit/IOPlatformExpert.h>     /* lavender (mk_haltrestart.py): PE_halt_restart, kPEHaltCPU */
'''),
    ('''static void
ud_reboot_bootloader(void)
{
''', '''static uint8_t ud_pon_type = 1;         /* lavender (mk_haltrestart.py): PS_HOLD reset type, 1 warm reset, 4 shutdown */

static void
ud_reboot_bootloader(void)
{
'''),
    ('''		r = spmi_update(PON_PS_HOLD_RST_CTL, 0x0f, 1);          /* warm reset */
	}
	if (r == 0) {
		r = spmi_update(PON_PS_HOLD_RST_CTL2, 0x80, 0x80);
		delay(500);
	}
	printf("LV USB: restart reason bootloader: %s (%d)\\n", r == 0 ? "set" : "FAILED", r);
''', '''		r = spmi_update(PON_PS_HOLD_RST_CTL, 0x0f, ud_pon_type);        /* warm reset (mk_haltrestart.py: or shutdown) */
	}
	if (r == 0) {
		r = spmi_update(PON_PS_HOLD_RST_CTL2, 0x80, 0x80);
		delay(500);
	}
	printf("LV USB: restart reason bootloader, PS_HOLD type %u: %s (%d)\\n", ud_pon_type, r == 0 ? "set" : "FAILED", r);
'''),
    ('''/* PSCI SYSTEM_RESET: a cold reset, the phone then boots its installed system. */
''', '''/*
 * lavender (mk_haltrestart.py): iOS's own restart and power off (reboot(2): "slide to power off", Settings > General >
 * Shut Down). Nobody had taken PE_halt_restart: the kernel span for ever under the spinner. A restart ends in the
 * boot loader, as lv:fastboot (iOS starts from there on this phone); a power off is PS_HOLD type SHUTDOWN.
 * lv_halt=0: no handler, as before; lv_halt=2: a power off ends in the boot loader too.
 */
static uint32_t lv_halt_mode = 1;

static int
lv_halt_restart(unsigned int type)
{
	if (lv_halt_mode == 0 || (type != kPERestartCPU && type != kPEHaltCPU)) {
		return -1;                              /* panic stages, paging off: as before */
	}
	const bool off = type == kPEHaltCPU && lv_halt_mode != 2;
	const char *why = off ? "iOS power off" : type == kPEHaltCPU ? "iOS power off (lv_halt=2: into the boot loader)" :
	    "iOS restart";

	printf("LV USB: %s\\n", why);
	ud_rb_arm(why);
	ud_reboot_sync(why);
	if (ud_rb_stage != 0) {
		ud_rb_stage = 4;
	}
	delay(300000);                                  /* the lines above out over USB */
	ud_pon_type = off ? 4 : 1;
	ud_reboot_bootloader();
	return -1;
}

/* PSCI SYSTEM_RESET: a cold reset, the phone then boots its installed system. */
'''),
    ('''	lv_stall_prepare();     /* lavender (mk_stall.py) */
''', '''	lv_stall_prepare();     /* lavender (mk_stall.py) */
	(void)PE_parse_boot_argn("lv_halt", &lv_halt_mode, sizeof(lv_halt_mode));       /* lavender (mk_haltrestart.py) */
	if (lv_halt_mode != 0) {
		PE_halt_restart = lv_halt_restart;
	}
'''),
])
print('mk_haltrestart: ok')
