"""lavender: the Gold cores at most 1747 MHz while the camera streams, unless touched (patch 1508).
The Photo preview keeps the Gold governor at 2208 MHz half of the time (its busiest Gold core goes over 70 % in a
100 ms window with every few frames: ISP band, JPEG strip, CMCapture), 3.95 W in all against 2.2 W on the home
screen and the hottest sensor +7 C in a minute (runs ht1218b, ht1218l). The frame work is steady: at 1747 MHz the
same 30 camera frames and 30 screen frames a second, no late frame, 0.3 W less and no rise in that minute
(run ht1218m, lv_cpu_max_l=91). A higher up-threshold (lv_cpu_dvfs_up=90) only made the clock jump 1113 <-> 2208:
no gain (run ht1218i).
Now, while the camera's frames come (sweet_cam.c cam_live_up), the governor's own steps stop at lv_cpu_cam_l
(default 91 = 1747 MHz; 0: off); a touch still takes the cores to the top for lv_cpu_touch_ms (shutter, mode
switches, the photo's processing right after the tap).
usage: python mk_cpucam.py XNU_TREE
"""
import sys
T = sys.argv[1]
def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:70])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)
edit('/bsd/dev/sweet_cam.c', [
    ('''void
lv_cam_live_stop(void)
{
	cam_live_on = 0;
}
''', '''void
lv_cam_live_stop(void)
{
	cam_live_on = 0;
}

/* lavender (mk_cpucam.py): the camera's frames are coming (LavenderMetrics.cpp's Gold governor) */
uint32_t lv_cam_streaming(void);
uint32_t
lv_cam_streaming(void)
{
	return cam_live_on && cam_live_up;
}
'''),
])
edit('/iokit/Kernel/arm/LavenderMetrics.cpp', [
    ('''static volatile bool cd_running;
''', '''static volatile bool cd_running;
static uint32_t cd_cam = 91;                    /* lavender (mk_cpucam.py): lv_cpu_cam_l, the L while the camera streams */
extern "C" uint32_t lv_cam_streaming(void);     /* bsd/dev/sweet_cam.c */
'''),
    ('''	(void)PE_parse_boot_argn("lv_cpu_max_l", &cd_max, sizeof(cd_max));
	if (cd_ms < 20) {''', '''	(void)PE_parse_boot_argn("lv_cpu_max_l", &cd_max, sizeof(cd_max));
	(void)PE_parse_boot_argn("lv_cpu_cam_l", &cd_cam, sizeof(cd_cam));     /* (mk_cpucam.py) */
	if (cd_ms < 20) {'''),
    ('''		if (want < cd_min) {
			want = cd_min;                  /* (a range pinned from outside, cd_pin()) */
		}''', '''		if (!touch && cd_cam >= cd_step[0] && want > cd_cam && lv_cam_streaming()) {
			want = cd_cam;                  /* (mk_cpucam.py) the camera's steady frame work */
		}
		if (want < cd_min) {
			want = cd_min;                  /* (a range pinned from outside, cd_pin()) */
		}'''),
])
print('mk_cpucam: ok')
