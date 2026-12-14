r"""lavender: a still goes out after H10ISP's capture command, not when its buffers come (patch 1439).

A front-camera photo crashed mediaserverd (run cf1214zs: SIGTRAP in dispatch_group_leave under
BWStillImageCoordinatorNode captureStream:stillImageCaptureError:), and the screen stayed dark. The front camera
flashes with the display, so H10ISP gives the still's buffers (pools 2 + 3) on the prepare command (op 0x135) and
sends the capture command (op 0x21c, StillImageCaptureNow) only after that. The frame tick gave the still as soon as the
buffers were there, before the capture command. H10ISP counts a still as pending in StillImageCaptureNow and counts it
back in MyH10ISPFrameReceivedProc, so this still arrived with nothing pending: the photo went down the pipeline, but
the count stayed 1. When the stream stopped, H10ISPCaptureStreamStopInternal posted StillImageCaptureFailure for that
count, and the coordinator node left its dispatch group a second time. A rear photo had the capture command first.

Now every op 0x21c allows one still. A still pair that waits lv_isp_still_wait ms (default 1000) without a capture
command still goes out, with a log line, so another capture path cannot hang. lv_isp_still_wait=0 gives stills when
their buffers come, as before.

usage: python mk_ispstillreq.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:80])
    s = s.replace(old, new)


rep('''static uint32_t s_isp_sess_sends, s_isp_nopair;    /* lavender (mk_ispsesslog.py): per session */
''', '''static uint32_t s_isp_sess_sends, s_isp_nopair;    /* lavender (mk_ispsesslog.py): per session */
/* lavender (mk_ispstillreq.py): stills asked for by the capture command (op 0x21c); how long (ms) a still's buffers
 * wait for one (lv_isp_still_wait, 0: no wait); since when a still's buffers wait */
static volatile uint32_t s_isp_still_req;
static uint32_t s_isp_still_wait = 1000;
static uint64_t s_isp_still_since;
''')

# a helper: is a still pair queued (without taking it)
rep('''/* lavender (mk_ispvideo.py): one image of pool pi out of the queue (a second output of the same frame) */''',
    '''/* lavender (mk_ispstillreq.py): one image of pool pi and one metadata buffer of pool pm are in the queue */
static bool
isp_has_pair(uint32_t pi, uint32_t pm)
{
	IOLockLock(s_isp_lock);
	bool img = false, md = false;
	for (uint32_t i = 0; i < s_isp_nbuf; i++) {
		if (s_isp_buf[i].pool == pi && isp_is_picture(s_isp_buf[i].fmt)) {
			img = true;
		} else if (s_isp_buf[i].pool == pm && s_isp_buf[i].fmt == 0) {
			md = true;
		}
	}
	IOLockUnlock(s_isp_lock);
	return img && md;
}

/* lavender (mk_ispvideo.py): one image of pool pi out of the queue (a second output of the same frame) */''')

rep('''	/* (mk_ispstill.py) a still asked for (pools 2 + 3) goes first */
	if (isp_take_pair(2, 3, &bi, &bm)) {
		isp_still(&bi, &bm);
	}''', '''	/* (mk_ispstill.py) a still asked for (pools 2 + 3) goes first; lavender (mk_ispstillreq.py): once H10ISP sent
	 * the capture command - the front camera's buffers come on the prepare command, before it */
	bool still = s_isp_still_wait == 0 || s_isp_still_req != 0;
	if (!still && isp_has_pair(2, 3)) {
		uint64_t now = mach_absolute_time(), ns = 0;
		if (s_isp_still_since == 0) {
			s_isp_still_since = now;
		}
		absolutetime_to_nanoseconds(now - s_isp_still_since, &ns);
		if (ns / 1000000 >= s_isp_still_wait) {
			LOG("t=%u a still's buffers waited %llu ms without a capture command: the still goes out", isp_ms(),
			    ns / 1000000);
			still = true;
		}
	}
	if (still && isp_take_pair(2, 3, &bi, &bm)) {
		if (s_isp_still_req != 0) {
			s_isp_still_req--;
		}
		s_isp_still_since = 0;
		isp_still(&bi, &bm);
	}''')

rep('''	const char *what = "unknown, zeros";
	switch (op) {
''', '''	const char *what = "unknown, zeros";
	switch (op) {
	case 0x21c:
		/* lavender (mk_ispstillreq.py): StillImageCaptureNow's capture command: one still may go out */
		s_isp_still_req++;
		what = "still capture: one still";
		break;
''')

rep('''		(void)PE_parse_boot_argn("lv_isp_wait", &s_isp_wait, sizeof(s_isp_wait));
		s_isp_run = 1;''', '''		(void)PE_parse_boot_argn("lv_isp_wait", &s_isp_wait, sizeof(s_isp_wait));
		(void)PE_parse_boot_argn("lv_isp_still_wait", &s_isp_still_wait, sizeof(s_isp_still_wait));
		s_isp_still_req = 0;                    /* (mk_ispstillreq.py) */
		s_isp_still_since = 0;
		s_isp_run = 1;''')
open(path, 'w', newline='').write(s)
