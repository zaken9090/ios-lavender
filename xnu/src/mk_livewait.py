r"""lavender: a camera start waits for the last session's stop (patch 1448).

lv_cam_live_stop only asks the live thread to stop; the thread then parks the lens (mk_actslew.py), stops the
sensor and switches the camera modules off, which takes ~100-200 ms. Since H10ISP's stop no longer waits 2.2 s
for its buffers (mk_ispreturn.py), a mode change can start the camera again before that: lv_cam_live_start found
the camera busy and gave up, the ISP ran without frames, and after 2 s mediaserverd reset the capture session
(AVFoundation error -11819 in the Camera app: run tl1214c, slo-mo to time-lapse 85 ms apart). Now a start that
finds the last live session stopping waits for it (5 ms steps, at most lv_cam_startwait_ms, default 1500) and then
starts; only a start during a running session (or a lv:camraw one) still reports the camera busy.

usage: python mk_livewait.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''void
lv_cam_live_start(unsigned front)
{
	thread_t thread;

	if (!OSCompareAndSwap(0, 1, &cam_busy)) {
		printf("LV CAM: live: the camera is busy\\n");
		return;
	}''', '''void
lv_cam_live_start(unsigned front)
{
	thread_t thread;
	uint32_t waitms = 1500, waited = 0;     /* (mk_livewait.py) */

	(void)PE_parse_boot_argn("lv_cam_startwait_ms", &waitms, sizeof(waitms));
	while (!OSCompareAndSwap(0, 1, &cam_busy)) {
		/* (mk_livewait.py) the last live session is still stopping (lens park, sensor off): wait for it */
		if (cam_mode != 2 || cam_live_on || waited >= waitms) {
			printf("LV CAM: live: the camera is busy (waited %u ms)\\n", waited);
			return;
		}
		delay(5000);
		waited += 5;
	}
	if (waited != 0) {
		printf("LV CAM: live: waited %u ms for the last session to stop\\n", waited);
	}''')
open(path, 'w', newline='').write(s)
print('ok')
