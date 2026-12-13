r"""lavender: no preview frame leaves the ISP driver before the sensor has given one (patch 1418).

The frame tick starts with the stream, the sensor needs about a second more (init and mode tables over CCI, the
first frame through the RDI path). Until then every preview buffer went out with the test pattern: colour
stripes on the screen each time the camera started (seen in the preview after mediaserverd restarted, run
ph1213zk).

As with the ISP firmware, frames start with the sensor's first one: the tick only re-arms itself while the
camera driver has no frame, for at most lv_isp_wait ms (default 3000; then the pattern, with a line - a sensor
that never streams stays visible; 0: the pattern at once, as before). The test-pattern mode (lv_isp_frames=1)
is not changed.

usage: python mk_ispwait.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old[:60])
    s = s.replace(old, new)


sub('''static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)
{
	if (!s_isp_run) {
		return;
	}
''', '''/* lavender (mk_ispwait.py): lv_isp_wait = how long (ms) the first frame waits for the sensor's first one */
static uint32_t s_isp_wait = 3000, s_isp_seen, s_isp_waited;

static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)
{
	if (!s_isp_run) {
		return;
	}
	if (s_isp_frames == 2 && !s_isp_seen) {
		const uint8_t *raw;
		uint32_t rw, rh, rs, seq, front;
		const uint32_t fps = s_isp_fps ? s_isp_fps : 30;
		if (lv_cam_live_frame(&raw, &rw, &rh, &rs, &seq, &front) == 0) {
			s_isp_seen = 1;
			LOG("t=%u the sensor's first frame after %u ms", isp_ms(), s_isp_waited * 1000 / fps);
		} else if (s_isp_waited * 1000 / fps < s_isp_wait) {
			s_isp_waited++;
			isp_arm();
			return;
		} else {
			s_isp_seen = 1;
			LOG("t=%u no sensor frame in %u ms: the test pattern", isp_ms(), s_isp_waited * 1000 / fps);
		}
	}
''')

sub('''		s_isp_run = 1;
		s_isp_live_ch =''', '''		s_isp_seen = 0;                         /* (mk_ispwait.py) */
		s_isp_waited = 0;
		(void)PE_parse_boot_argn("lv_isp_wait", &s_isp_wait, sizeof(s_isp_wait));
		s_isp_run = 1;
		s_isp_live_ch =''')

open(path, 'w', newline='').write(s)
print('mk_ispwait: ok')
