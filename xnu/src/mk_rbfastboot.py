"""lavender: a reset the kernel did not ask for ends in the bootloader (patch 1348).

The phone starts iOS only from fastboot. A reset the kernel did not ask for (boot mj1: a fault inside the
firmware) started the stock system instead, and somebody had to bring the phone back to fastboot by hand.
"lv:fastboot" writes the restart reason "bootloader" into the PMIC (PON_SOFT_RB_SPARE) right before its reset;
the bootloader clears it when it reads it. Now the kernel writes it at its start as well (lv_rb_fastboot=0:
not), so a later reset - whoever makes it - ends in fastboot. "lv:reset" (the installed system is wanted)
clears the reason first; DIAG "lv:coldreset" is the same firmware reset with the reason left in place, to
check where an unexpected reset ends.

usage: python mk_rbfastboot.py XNU_TREE   (after mk_gpurail.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/dev/sweet_usb.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	lv_stall_ps = ml_io_map(PS_HOLD_PA, 0x1000);
''', '''	lv_stall_ps = ml_io_map(PS_HOLD_PA, 0x1000);
	{
		/* lavender (mk_rbfastboot.py): the restart reason is there before anything can reset the phone */
		uint32_t rb = 1;
		(void)PE_parse_boot_argn("lv_rb_fastboot", &rb, sizeof(rb));
		if (rb) {
			int r = spmi_update(PON_SOFT_RB_SPARE, 0xfe, (uint8_t)(PON_REASON_BOOTLOADER << 1));
			printf("LV USB: restart reason bootloader set ahead: %s (%d)\\n", r == 0 ? "done" : "FAILED", r);
		}
	}
''')

sub('''			ud_rb_stage = 4;
		}
		ud_system_reset();''', '''			ud_rb_stage = 4;
		}
		(void)spmi_update(PON_SOFT_RB_SPARE, 0xfe, 0);  /* (mk_rbfastboot.py: this reset is meant to start the installed system) */
		ud_system_reset();
	} else if (strcmp(cmd, "lv:coldreset") == 0) {
		printf("LV USB: firmware reset, the restart reason left as it is (mk_rbfastboot.py)\\n");
		ud_reboot_sync("lv:coldreset");
		ud_sleep_ms(200);
		ud_system_reset();''')

open(p, 'w', newline='\n').write(s)
print('mk_rbfastboot: ok')
