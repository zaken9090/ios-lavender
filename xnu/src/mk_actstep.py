r"""lavender: the AF moves the lens in small steps, as the actuator's power-on does (patch 1457).

The camera thread wrote the AF's lens codes as they came: jumps of 64 codes in a scan, up to 320 back to the best
one. At Slo-mo's 60 frames/s the lens then stayed soft although the AF had found the sharp code (runs vc1215f,
af1215c-e: the code written was 704), while the same code reached in lv_act_slew steps at power-on was sharp (runs
af1215b, af1215f). Now the live loop moves the lens by at most lv_act_slew codes (default 16) each pass (~2 ms):
a 64-code step takes ~8 ms, the way back from the scan's end ~40 ms, well inside the AF's settle time.

usage: python mk_actstep.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
old = '''		if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af) {
			werr |= cam_act_move(af) << 8;
		}'''
new = '''		if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af) {
			/* lavender (mk_actstep.py): at most lv_act_slew codes a pass, as cam_act_glide */
			const uint32_t was = cam_live_af;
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
open(p, 'w', newline='').write(s)
print('ok')
