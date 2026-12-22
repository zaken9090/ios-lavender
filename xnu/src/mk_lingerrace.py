"""lavender: a start of the other camera ends the standby it did not see yet (patch 1577).

The user's report: in Time-lapse the switch from the main camera to the front one comes late, the screen black meanwhile.
1464 lets a stopped session wait in standby (4 s) for a start of the same camera; a start of another camera sets
cam_linger_abort. But lv_cam_live_start looked at cam_lingering once, before its wait: when it came while the old session was
still on its way down (stopping the pixel path, the stop table: before cam_live_linger), there was no standby to end yet,
the session then went into its standby with the flag cleared and stayed there for 4 s, and the start gave up after 1.5 s
("the camera is busy (waited 1500 ms)", run flip2). iOS saw no frame for 2 s, closed and opened the camera again: 4.5 s of a
black preview instead of 0.9 s.

Now the start looks at the standby at every step of its wait: the same camera and mode resumes it, another ends it.

usage: python mk_lingerrace.py XNU_TREE   (after mk_battboot.py)
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''/* lavender (mk_camlive.py) */
void
lv_cam_live_start(unsigned front)
{
	thread_t thread;
	uint32_t waitms = 1500, waited = 0;     /* (mk_livewait.py) */

	(void)PE_parse_boot_argn("lv_cam_startwait_ms", &waitms, sizeof(waitms));
	/* (mk_camlinger.py) the sensor waiting in standby: the same camera and mode resumes, another ends the wait */
	if (cam_lingering == 1) {
		unsigned lres = front ? 1 : cam_live_fps_next > 90 ? 5 : cam_live_fps_next > 60 ? 4 : cam_live_fps_next > 30 ? 3 : 2;
''', '''/*
 * lavender (mk_camlinger.py) the sensor waiting in standby: the same camera and mode resumes (true), another ends the wait.
 * (mk_lingerrace.py) asked again while a start waits: the old session may reach its standby only then.
 */
static bool
cam_linger_take(unsigned front)
{
	if (cam_lingering == 1) {
		unsigned lres = front ? 1 : cam_live_fps_next > 90 ? 5 : cam_live_fps_next > 60 ? 4 : cam_live_fps_next > 30 ? 3 : 2;
''')
sub('''			printf("LV CAM: live: the %s camera resumes from standby\\n", front ? "front" : "main");
			return;
		}
		cam_linger_abort = 1;
	}
	while (!OSCompareAndSwap(0, 1, &cam_busy)) {
''', '''			printf("LV CAM: live: the %s camera resumes from standby\\n", front ? "front" : "main");
			return true;
		}
		cam_linger_abort = 1;
	}
	return false;
}

/* lavender (mk_camlive.py) */
void
lv_cam_live_start(unsigned front)
{
	thread_t thread;
	uint32_t waitms = 1500, waited = 0;     /* (mk_livewait.py) */

	(void)PE_parse_boot_argn("lv_cam_startwait_ms", &waitms, sizeof(waitms));
	if (cam_linger_take(front)) {
		return;
	}
	while (!OSCompareAndSwap(0, 1, &cam_busy)) {
		if (cam_linger_take(front)) {           /* (mk_lingerrace.py) */
			return;
		}
''')
open(p, 'w', newline='').write(s)
