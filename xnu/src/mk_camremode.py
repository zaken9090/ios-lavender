"""lavender: another frame rate without switching the camera off (patch 1484).

Photo to Video resumes the sensor from standby in 0.1 s (mk_camlinger.py), but to and from Slo-mo the sensor's mode
changes (2..5: 2000x1500 at 30, 60, 90, 120 frames/s), and the driver switched the module off and on: 0.4 s to stop and
0.9 s for rails, clocks, the init table and the lens, all with a black preview. The modes differ in their register table
only. The standby is claimed for any of them now: the sensor stands still, gets the new mode's table and our exposure and
streams again; rails, clocks, the init table and the lens stay. Boot-arg lv_cam_remode=0: off and on as before.

usage: python mk_camremode.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''static bool
cam_lib_load(void)
{
''', '''static const uint8_t *cam_data;                 /* lavender (mk_camremode.py): the library's .data */
static uint32_t cam_data_size;

/* lavender (mk_camremode.py): the register table of a mode, from the library in memory */
static bool
cam_mode_load(uint32_t res)
{
	return cam_lib != NULL && cam_data != NULL && cam_table_at(cam_data, cam_data_size, 0x5c0d4 + 24016 * res, 3000, &cam_mode_tab) &&
	       cam_mode_tab.n >= 20;
}

static bool
cam_lib_load(void)
{
''')
sub('''	{
		const uint8_t *o = d + 0xae238 + 0x60 * cam_res;''', '''	cam_data = d;                           /* (mk_camremode.py) */
	cam_data_size = dsize;
	{
		const uint8_t *o = d + 0xae238 + 0x60 * cam_res;''')
sub('''	return cam_live_on && cam_res == res && cam_front == front;
}
''', '''	/* (mk_camremode.py) another of the back sensor's 2000x1500 modes: cam_live_run writes its table */
	return cam_live_on && cam_front == front && (cam_res == res || (!front && res >= 2 && cam_res >= 2));
}
''')
sub('''	const uint32_t lres = cam_res, lfront = cam_front;     /* (mk_camlinger.py) */
''', '''	const uint32_t lfront = cam_front;                     /* (mk_camlinger.py) */
	uint32_t lres = cam_res;
''')
sub('''		printf("LV CAM: live: resumed after standby (frames so far %u)\\n", done);
		continue;
''', '''		printf("LV CAM: live: resumed after standby (frames so far %u)\\n", done);
		if (cam_res != lres) {          /* (mk_camremode.py) */
			uint64_t tm = mach_absolute_time(), mns = 0;
			if (!cam_mode_load(cam_res)) {
				printf("LV CAM: live: mode %u has no table\\n", cam_res);
				break;
			}
			int mbad = cam_write_table(&cam_mode_tab, "mode");
			vts = 0;
			(void)cam_reg(1, cam_addr, 0x0340, 2, 2, &vts);
			if (vts > 100 && vts < 0x8000) {
				cam_live_vts = vts;
			}
			exp = cam_live_want_exp;
			gain = cam_live_want_gain;
			if (ae) {
				mbad |= cam_live_expose(exp, gain) << 8;        /* (the table brought its own) */
			}
			bad += mbad;
			absolutetime_to_nanoseconds(mach_absolute_time() - tm, &mns);
			printf("LV CAM: live: mode %u to %u in standby: %u entries in %llu us, errors 0x%x, frame %u lines\\n", lres,
			    cam_res, cam_mode_tab.n, mns / 1000, mbad, vts);
			lres = cam_res;
		}
		continue;
''')
sub('''		if (lres == cam_res && front == cam_front && OSCompareAndSwap(1, 2, &cam_lingering)) {
			cam_live_seq = 0;
''', '''		uint32_t remode = 1;            /* (mk_camremode.py) */
		(void)PE_parse_boot_argn("lv_cam_remode", &remode, sizeof(remode));
		if (front == cam_front && (lres == cam_res || (remode && !front && cam_res >= 2)) &&
		    OSCompareAndSwap(1, 2, &cam_lingering)) {
			cam_live_seq = 0;
			cam_res = lres;
			cam_live_fps = front ? 30 : 30 * (lres - 1);
''')
open(p, 'w', newline='').write(s)
