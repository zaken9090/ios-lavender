"""lavender: the sensor waits in standby after a live session; the same camera resumes at once (patch 1464).

A Camera mode switch (Photo <-> Video) stops the live session and starts another a moment later. Every stop parked
the lens (a glide down to its rest, heard), sent the sensor its stop table and switched sensor, actuator and clocks
off; the start powered them up again, wrote the sensor's init and mode tables and glided the lens back out: 0.8 s to
the first frame and two lens moves the user hears at each switch (2026-12-15: "the lens jerks all the time"; "an
iPhone's is never heard").

Now (lv_cam_linger_ms, default 4000) the session's end only sends the stop table (the sensor's standby) and waits:
a start of the same camera at the same sensor mode within that time resumes the stream - the start table again,
the write master's buffer again, the lens where it is. Another camera or mode, or no start in time: the stop as
before (lens parked, everything off). lv_cam_linger_ms=0: the old way.

usage: python mk_camlinger.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:80], s.count(old))
    s = s.replace(old, new)


sub('''static void
cam_live_run(void)
{''', '''/*
 * lavender (mk_camlinger.py): after a live session the sensor waits in standby; lv_cam_live_start of the same camera
 * and mode claims it (1 -> 2), so the session resumes. 0 not waiting, 1 waiting, 2 claimed.
 */
static volatile UInt32 cam_lingering;
static volatile uint32_t cam_linger_abort;

static bool
cam_live_linger(uint32_t res, uint32_t front)
{
	uint32_t ms = 4000;
	(void)PE_parse_boot_argn("lv_cam_linger_ms", &ms, sizeof(ms));
	if (ms == 0) {
		return false;
	}
	cam_linger_abort = 0;
	OSMemoryBarrier();
	cam_lingering = 1;
	OSMemoryBarrier();
	for (uint32_t t = 0; t < ms && cam_lingering == 1 && !cam_linger_abort; t += 5) {
		IOSleep(5);
	}
	if (OSCompareAndSwap(1, 0, &cam_lingering)) {
		return false;                   /* nobody came (or another camera / mode is asked for) */
	}
	for (unsigned w = 0; w < 200 && !cam_live_on; w++) {   /* claimed: the start sets cam_live_on next */
		IOSleep(1);
	}
	cam_lingering = 0;
	return cam_live_on && cam_res == res && cam_front == front;
}

static void
cam_live_run(void)
{''')

sub('''	cam_act_on();                           /* lavender (mk_af.py) */
	if (!cam_rdi_on()) {''', '''	cam_act_on();                           /* lavender (mk_af.py) */
	const uint32_t lres = cam_res, lfront = cam_front;     /* (mk_camlinger.py) */
	uint32_t lsof = 0, ldone = 0, lovf = 0;
	for (;;) {                              /* (mk_camlinger.py) a session, and the ones that resume it */
	if (!cam_rdi_on()) {''')

sub('''	cam_live_up = 0;
	cam_act_off();                          /* lavender (mk_af.py) */
	(void)cam_write_table(&cam_stop, "stop");
	IOSleep(50);''', '''	cam_live_up = 0;
	lsof += sof;
	ldone += done;
	lovf += ovf;
	(void)cam_write_table(&cam_stop, "stop");
	if (cam_live_linger(lres, lfront)) {    /* (mk_camlinger.py) the same camera again: resume */
		printf("LV CAM: live: resumed after standby (frames so far %u)\\n", done);
		continue;
	}
	break;
	}
	cam_act_off();                          /* lavender (mk_af.py) */
	IOSleep(50);''')

sub('''	printf("LV CAM: live: stopped: start of frame %u, frames written %u, overflow %u\\n", sof, done, ovf);''',
    '''	printf("LV CAM: live: stopped: start of frame %u, frames written %u, overflow %u\\n", lsof, ldone, lovf);''')

sub('''	(void)PE_parse_boot_argn("lv_cam_startwait_ms", &waitms, sizeof(waitms));''', '''	(void)PE_parse_boot_argn("lv_cam_startwait_ms", &waitms, sizeof(waitms));
	/* (mk_camlinger.py) the sensor waiting in standby: the same camera and mode resumes, another ends the wait */
	if (cam_lingering == 1) {
		unsigned lres = front ? 1 : cam_live_fps_next > 90 ? 5 : cam_live_fps_next > 60 ? 4 : cam_live_fps_next > 30 ? 3 : 2;
		if (lres == cam_res && front == cam_front && OSCompareAndSwap(1, 2, &cam_lingering)) {
			cam_live_seq = 0;
			OSMemoryBarrier();
			cam_live_on = 1;
			printf("LV CAM: live: the %s camera resumes from standby\\n", front ? "front" : "main");
			return;
		}
		cam_linger_abort = 1;
	}''')

open(p, 'w', newline='\n').write(s)
print('mk_camlinger: ok')
