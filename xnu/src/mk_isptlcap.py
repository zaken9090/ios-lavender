"""lavender: a Time-lapse frame goes out on its own capture command (patch 1496).

Time-lapse takes each frame as a still (4224x2376, pools 2 and 3), but does not send StillImageCaptureNow (op 0x21c)
for it: after the still's settings (0xa39 .. 0x234) comes op 0x12a (48 bytes, second word 0x10000), seen only in
Time-lapse. With no capture command the buffers waited lv_isp_still_wait (1000 ms) every time, so a frame came every
3 s instead of every 0.5 s (CAMTimelapseSettings' first interval): 3 to 6 frames for a short recording, and a movie
of 3 frames does not play ("unsupported format", user test 2026-12-17). Now 0x12a counts as a capture command.
lv_isp_tlcap=0: as before.

usage: python mk_isptlcap.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:70])
    s = s.replace(a, b)


sub('''	case 0x135:
		/* lavender (mk_ispflash.py): PrepareCommand;''', '''	case 0x12a:
		/* lavender (mk_isptlcap.py): Time-lapse's capture command for its next frame (a still) */
		{
			static int tl = -1;
			if (tl < 0) {
				tl = 1;
				PE_parse_boot_argn("lv_isp_tlcap", &tl, sizeof(tl));
			}
			if (tl != 0) {
				s_isp_still_req++;
				what = "time-lapse capture: one still";
			}
		}
		break;
	case 0x135:
		/* lavender (mk_ispflash.py): PrepareCommand;''')
open(p, 'w', newline='').write(s)
print('mk_isptlcap: ok')
