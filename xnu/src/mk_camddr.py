"""lavender: the DRAM clock stays up while the camera runs, also with the display off.

Display off votes the DRAM down to 200 MHz (mk_ddrscreen.py). The screen locked over the open camera did that to a camera that still
streamed: its blocks overflowed (196 overflows in 5 s), a frame took 78 ms instead of 12, every core was busy with it, iOS never got to
stop the camera, and the phone hung. mk_camcx.py holds the CX rail for the same reason. The vote now waits until the camera's power is off; the
GPU governor's loop looks every round.

usage: python mk_camddr.py XNU_TREE (after mk_camcx.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/TopazRpm.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''extern "C" bool lv_cam_powered(void);             /* bsd/dev/sweet_cam.c (mk_camcx.py) */
''', '''extern "C" bool lv_cam_powered(void);             /* bsd/dev/sweet_cam.c (mk_camcx.py) */
static volatile UInt32 lv_ddr_waits;    /* lavender (mk_camddr.py): the display went off over a running camera */
static volatile UInt32 lv_ddr_loop;     /* the loop that looks after it runs */

static uint32_t lv_cx_mv(void);

static void
lv_ddr_vote(bool on)
{
	uint32_t khz = 0, off_khz = 200000;
	PE_parse_boot_argn("lv_ddr_khz", &khz, sizeof(khz));
	PE_parse_boot_argn("lv_ddr_off_khz", &off_khz, sizeof(off_khz));
	if (khz == 0 || off_khz == 0) {
		return;
	}
	const uint32_t want = on ? khz : off_khz;
	const bool ok = topaz_rpm_write(0, RPM_MEM_CLK, 0, RPM_KEY_KHZ, want);
	LOG("LVDDR screen %s: %u kHz -> %s, CX %u mV", on ? "on" : "off", want, ok ? "acked" : "FAILED", lv_cx_mv());
}
''')
sub('''	for (;;) {
		IOSleep(period);
		/* mk_gpurail.py: one look at the display a round''', '''	lv_ddr_loop = 1;                        /* (mk_camddr.py) */
	for (;;) {
		IOSleep(period);
		if (lv_ddr_waits != 0 && !lv_cam_powered() && OSCompareAndSwap(1, 0, &lv_ddr_waits)) {  /* (mk_camddr.py) */
			if (lv_gpu_scr_off != 0) {
				lv_ddr_vote(false);
			}
			if (lv_gpu_scr_off == 0) {      /* it came on meanwhile */
				lv_ddr_vote(true);
			}
		}
		/* mk_gpurail.py: one look at the display a round''')
sub('''	uint32_t khz = 0, off_khz = 200000;
	lv_gpu_scr_off = on ? 0 : 1;            /* (mk_gpurail.py: the GPU governor's loop does the rest) */
	PE_parse_boot_argn("lv_ddr_khz", &khz, sizeof(khz));
	PE_parse_boot_argn("lv_ddr_off_khz", &off_khz, sizeof(off_khz));
	if (khz == 0 || off_khz == 0) {
		return;
	}
	uint32_t want = on ? khz : off_khz;
	bool ok = topaz_rpm_write(0, RPM_MEM_CLK, 0, RPM_KEY_KHZ, want);
	LOG("LVDDR screen %s: %u kHz -> %s, CX %u mV", on ? "on" : "off", want, ok ? "acked" : "FAILED", lv_cx_mv());
''', '''	lv_gpu_scr_off = on ? 0 : 1;            /* (mk_gpurail.py: the GPU governor's loop does the rest) */
	if (on) {                               /* (mk_camddr.py) */
		lv_ddr_waits = 0;
	} else if (lv_ddr_loop != 0 && lv_cam_powered()) {
		lv_ddr_waits = 1;
		LOG("LVDDR screen off: the camera runs, the clock waits for it");
		return;
	}
	lv_ddr_vote(on);
''')
open(p, 'w', newline='\n').write(s)
