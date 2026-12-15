r"""lavender DIAG (patch 1457, to be removed): a line for each lens move of the camera thread.

Slo-mo at 60 frames/s is out of focus although the AF locks at the code that is sharp with a fixed lens (runs
af1215b-d). boot-arg lv_act_log=N: the first N moves of the live loop as "LV CAM: lens: t=MS frame F want W move
to C -> R" (default 0: none).

usage: python mk_actdiag.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:80], s.count(old))
    s = s.replace(old, new)


sub('''		uint32_t af = cam_live_want_af;
		if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af) {
			werr |= cam_act_move(af) << 8;
		}''', '''		uint32_t af = cam_live_want_af;
		if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af) {
			uint32_t was = cam_live_af;
			int mr = cam_act_move(af);
			werr |= mr << 8;
			/* lavender DIAG (mk_actdiag.py) */
			static uint32_t act_log = ~0u, act_n;
			if (act_log == ~0u) {
				act_log = 0;
				PE_parse_boot_argn("lv_act_log", &act_log, sizeof(act_log));
			}
			if (act_n < act_log) {
				act_n++;
				uint64_t ms = 0;
				absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ms);
				printf("LV CAM: lens: t=%llu frame %u from %u move to %u -> %d\\n", ms / 1000000, sof, was, af, mr);
			}
		}''')
open(p, 'w', newline='').write(s)
print('ok')
