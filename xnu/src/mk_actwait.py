r"""lavender: a lens code goes to the DW9800 only when it stands (patch 1457).

The S5KGM1's actuator (DW9800, codes at 0x03/0x04) runs its own ringing control: bit 0 of its status (0x05) is set
while it moves, and a code written then is dropped. Reading the chip back during autofocus scans (run af1215o)
showed it busy after 4 of 5 writes 3 ms apart and holding 16 codes short of the code the AF had chosen. The camera
thread now writes the AF's code only when the chip stands (it tries again on the next pass, ~2 ms later), and the
power-on / park glide waits up to 20 ms a step for it. lv_act_wait=0: write regardless, as before.

usage: python mk_actwait.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static uint32_t cam_act_slew = 16, cam_act_slew_us = 1000;
''', '''static uint32_t cam_act_slew = 16, cam_act_slew_us = 1000;
static uint32_t cam_act_wait = 1;                        /* lavender (mk_actwait.py) */

/*
 * lavender (mk_actwait.py): a DW98xx (the code at 0x03) is still moving: bit 0 of its status at 0x05. It runs its
 * own ringing control and drops a code written while it moves. lv_act_wait=0: write regardless.
 */
static bool
cam_act_busy(void)
{
	uint32_t st = 0;
	return cam_act_wait != 0 && cam_act.reg == 0x03 && cam_reg(1, cam_act.addr, 0x05, 1, 1, &st) == 0 && (st & 1) != 0;
}
''')
sub('''		bad = cam_act_move(at);
''', '''		for (unsigned w = 0; w < 20 && cam_act_busy(); w++) {
			delay(1000);                    /* (mk_actwait.py) */
		}
		bad = cam_act_move(at);
''')
sub('''	PE_parse_boot_argn("lv_act_slew_us", &cam_act_slew_us, sizeof(cam_act_slew_us));
''', '''	PE_parse_boot_argn("lv_act_slew_us", &cam_act_slew_us, sizeof(cam_act_slew_us));
	PE_parse_boot_argn("lv_act_wait", &cam_act_wait, sizeof(cam_act_wait));        /* (mk_actwait.py) */
''')
sub('''		if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af) {''',
    '''		if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af && !cam_act_busy()) {   /* (mk_actwait.py) */''')
open(p, 'w', newline='').write(s)
print('mk_actwait: ok')
