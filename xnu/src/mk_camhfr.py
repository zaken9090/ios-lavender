r"""lavender: high frame rates - the sensor mode follows the frame rate iOS asks for (patch 1451).

The live camera always ran the S5KGM1's 2000x1500 mode at 30 frames/s, so Slo-mo (H10ISP config 3, maximum frame
rate 240 by command 0x208) recorded 30 real frames a second. The sensor library has the same 2000x1500 picture at
60, 90 and 120 frames/s (modes 3, 4, 5). Now the kernel keeps the maximum frame rate each channel was given
(0x208, 8.8 fixed point) and the camera start picks the slowest back sensor mode that reaches it (at most 120);
the frame tick runs at the sensor's rate and the AE's 10 ms steps follow it. The front OV13855 stays at 30.
Off by default (lv_cam_hfr=1 turns it on, lv_cam_hfr_max caps the rate, default 120): the frames reach iOS, but
the conversion on the CPU and the encoder (22-29 ms a 1080p frame at 300 MHz) cannot keep up - at 120 the CPU is
saturated and the Camera app missed the record button (runs hf1214b/f), at 60 half the frames are dropped
(hf1214e). Real slow motion needs the conversion off the CPU.

usage: python mk_camhfr.py XNU_TREE
"""
import sys

tree = sys.argv[1]
S = {}


def load(p):
    S[p] = open(f'{tree}/{p}', newline='').read()


def sub(p, old, new):
    assert S[p].count(old) == 1, (p, old[:70], S[p].count(old))
    S[p] = S[p].replace(old, new)


cam = 'bsd/dev/sweet_cam.c'
isp = 'iokit/Kernel/arm/LavenderIsp.cpp'
load(cam)
load(isp)

# --- sweet_cam.c: the rate the next live start uses
sub(cam, '''static unsigned cam_res = 2, cam_mclk = 24;''', '''static unsigned cam_res = 2, cam_mclk = 24;
static unsigned cam_live_fps = 30, cam_live_fps_next = 30;     /* lavender (mk_camhfr.py) */''')

sub(cam, '''	unsigned res = front ? 1 : 2;''', '''	/* lavender (mk_camhfr.py): the back sensor's 2000x1500 modes 2..5 run at 30, 60, 90, 120 frames/s */
	unsigned res = front ? 1 : cam_live_fps_next > 90 ? 5 : cam_live_fps_next > 60 ? 4 : cam_live_fps_next > 30 ? 3 : 2;
	cam_live_fps = front ? 30 : 30 * (res - 1);''')

sub(cam, '''void
lv_cam_live_stop(void)
{''', '''/* lavender (mk_camhfr.py): the frame rate the next live start should reach; returns the sensor's rate for it */
unsigned lv_cam_live_rate(unsigned front, unsigned fps);
unsigned
lv_cam_live_rate(unsigned front, unsigned fps)
{
	uint32_t on = 0, max = 120;
	(void)PE_parse_boot_argn("lv_cam_hfr", &on, sizeof(on));
	(void)PE_parse_boot_argn("lv_cam_hfr_max", &max, sizeof(max));
	if (!on || front || fps <= 30) {
		cam_live_fps_next = 30;
	} else {
		fps = fps > max ? max : fps;
		cam_live_fps_next = fps > 90 ? 120 : fps > 60 ? 90 : fps > 30 ? 60 : 30;
	}
	return cam_live_fps_next;
}

void
lv_cam_live_stop(void)
{''')

sub(cam, '''	uint32_t p10 = vts * 3 / 10;            /* lines in 10 ms at 30 frames/s */''',
    '''	uint32_t p10 = vts * cam_live_fps / 100;        /* lines in 10 ms (mk_camhfr.py: at the sensor's rate) */''')

# --- LavenderIsp.cpp
sub(isp, '''extern "C" void lv_cam_live_start(unsigned front);''', '''extern "C" void lv_cam_live_start(unsigned front);
extern "C" unsigned lv_cam_live_rate(unsigned front, unsigned fps);   /* (mk_camhfr.py) */''')

sub(isp, '''static uint32_t s_isp_cfg_sel[4] = { 8, 0, 3, 0 };''', '''static uint32_t s_isp_cfg_sel[4] = { 8, 0, 3, 0 };
static uint32_t s_isp_maxfps[4];        /* lavender (mk_camhfr.py): SetMaximumFrameRate per channel, 8.8 */
static uint32_t s_isp_fps_arg;          /* lv_isp_fps given: a fixed tick */''')

sub(isp, '''	case 0x814:
		isp_put16(buf, len, 0xc, 0x400);''', '''	case 0x208:
		/* lavender (mk_camhfr.py): SetMaximumFrameRate (8.8): the next camera start's sensor mode follows it */
		if (a0 < 4) {
			s_isp_maxfps[a0] = a1;
		}
		what = "maximum frame rate";
		break;
	case 0x814:
		isp_put16(buf, len, 0xc, 0x400);''')

sub(isp, '''		if (s_isp_frames == 2) {
			uint32_t front = args->scalarInputCount >= 1 && args->scalarInput[0] == 2 ? 1 : 0;
			(void)PE_parse_boot_argn("lv_cam_live_front", &front, sizeof(front));       /* test: the front sensor on any channel */''',
    '''		if (s_isp_frames == 2) {
			uint32_t front = args->scalarInputCount >= 1 && args->scalarInput[0] == 2 ? 1 : 0;
			(void)PE_parse_boot_argn("lv_cam_live_front", &front, sizeof(front));       /* test: the front sensor on any channel */
			/* lavender (mk_camhfr.py): the sensor mode for the asked frame rate; the frame tick runs at its rate */
			uint32_t r = lv_cam_live_rate(front, (s_isp_maxfps[s_isp_live_ch] + 128) >> 8);
			if (!s_isp_fps_arg) {
				s_isp_fps = r;
			}''')

sub(isp, '''	PE_parse_boot_argn("lv_isp_fps", &s_isp_fps, sizeof(s_isp_fps));''',
    '''	s_isp_fps_arg = PE_parse_boot_argn("lv_isp_fps", &s_isp_fps, sizeof(s_isp_fps));''')

for p in S:
    open(f'{tree}/{p}', 'w', newline='').write(S[p])
print('ok')
