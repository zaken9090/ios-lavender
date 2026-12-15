r"""lavender: the AF's lens comes to its code from below and in small steps (patch 1457).

The camera thread wrote the AF's lens codes as they came: jumps of 64 codes in a scan, up to 320 back to the best
one. At Slo-mo's 60 frames/s the lens then stayed soft although the AF had found the sharp code (runs vc1215f,
af1215c-e: the code written was 704), while the same code reached in lv_act_slew steps at power-on was sharp (runs
af1215b, af1215f). Now the live loop moves the lens by at most lv_act_slew codes (default 16) each pass (~2 ms):
a 64-code step takes ~8 ms. That alone stayed soft (run af1215g): the scan measures each code coming up, the
power-on glide comes up, but the way back to the best code went down, and the voice-coil stops elsewhere coming
down. A move down now goes lv_act_hyst codes (default 48, 0 = off) under the target first, then up to it.
Reading the chip back (run af1215o) showed the real fault: the DW9800 does its own ringing control and drops a code
written while it still moves; it held 16 codes short of ours. A code is now written only when the chip's status
says it stands (lv_act_wait=1).

usage: python mk_actstep.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
old = '''		uint32_t af = cam_live_want_af;
		if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af) {
			werr |= cam_act_move(af) << 8;
		}'''
new = '''		uint32_t af = cam_live_want_af;
		/*
		 * lavender (mk_actstep.py): the lens comes to a code from below, as in the AF's scan (a voice coil stops
		 * elsewhere coming down): first to lv_act_hyst codes under it (dip), then up; at most lv_act_slew codes a pass
		 */
		if (cam_act.ok && !cam_front && af != 0xffffffffu && (af != cam_live_af || dip != 0xffffffffu) && !cam_act_busy()) {
			const uint32_t want = af, was = cam_live_af;
			if (dipfor != want) {
				dip = 0xffffffffu;
			}
			if (dip == 0xffffffffu && cam_act_hyst != 0 && was != 0xffffffffu && want < was) {
				dip = want > cam_act_hyst ? want - cam_act_hyst : 0;
				dipfor = want;
			}
			if (dip != 0xffffffffu && was == dip) {
				dip = 0xffffffffu;              /* (dipfor stays: no new dip on the way up) */
			}
			if (dip != 0xffffffffu) {
				af = dip;
			}
			if (cam_act_slew != 0 && was != 0xffffffffu) {
				const uint32_t d = was > af ? was - af : af - was;
				if (d > cam_act_slew) {
					af = was > af ? was - cam_act_slew : was + cam_act_slew;
				}
			}
			werr |= cam_act_move(af) << 8;
		}'''
assert s.count(old) == 1
s = s.replace(old, new)
old = '''static uint32_t cam_act_slew = 16, cam_act_slew_us = 1000;
'''
assert s.count(old) == 1
s = s.replace(old, old + '''static uint32_t cam_act_hyst = 48, cam_act_wait = 1;      /* lavender (mk_actstep.py) */

/*
 * lavender (mk_actstep.py): a DW98xx (the code at 0x03) is still moving: bit 0 of its status at 0x05. It runs its
 * own ringing control and drops a code written while it moves (run af1215o: busy after 4 of 5 writes 3 ms apart,
 * the chip held 16 codes short of ours). lv_act_wait=0: write regardless.
 */
static bool
cam_act_busy(void)
{
	uint32_t st = 0;
	return cam_act_wait != 0 && cam_act.reg == 0x03 && cam_reg(1, cam_act.addr, 0x05, 1, 1, &st) == 0 && (st & 1) != 0;
}
''')
old = '''		bad = cam_act_move(at);
'''
assert s.count(old) == 1
s = s.replace(old, '''		for (unsigned w = 0; w < 20 && cam_act_busy(); w++) {
			delay(1000);                    /* (mk_actstep.py) */
		}
		bad = cam_act_move(at);
''')
old = '''	PE_parse_boot_argn("lv_act_slew_us", &cam_act_slew_us, sizeof(cam_act_slew_us));
'''
assert s.count(old) == 1
s = s.replace(old, old + '''	PE_parse_boot_argn("lv_act_hyst", &cam_act_hyst, sizeof(cam_act_hyst));       /* (mk_actstep.py) */
	PE_parse_boot_argn("lv_act_wait", &cam_act_wait, sizeof(cam_act_wait));
''')
old = '''	uint32_t sof = 0, done = 0, ovf = 0, said = 0, nset = 0;
'''
assert s.count(old) == 1
s = s.replace(old, old + '''	uint32_t dip = 0xffffffffu, dipfor = 0xffffffffu;      /* (mk_actstep.py) */
''')
open(p, 'w', newline='').write(s)
print('ok')
