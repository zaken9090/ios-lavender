"""lavender: who makes a frame late - backboardd's own frame, its wait for the GPU, or a late start (S5).

Settings scrolls at 57-60 fps with 4-11 % of frames late (a gap of 2+ panel periods, kernel SWEET FPS), on
every kernel and clock since 1173. To see where those frames are lost, with boot-arg glpace=1 eagl adds one
line a second (from the drawing thread: one say() a second, as the kernel's own lines):

  redwood-gl: pace N frames, L late (M periods missed): long R (gpu G), start S, both B;
              render avg A max X us, gpu-wait max W us, start max I us

  late    a frame that ended more than 1.5 panel periods (glpace_us, default 16667) after the one before
  long    of the late ones: the frame itself (first GL call to its end) took more than a period
  gpu     of the long ones: more than half a period of it was the end-of-frame wait (fence / glFinish)
  start   of the late ones: the frame was short, but began more than half a period after the one before
          ended - backboardd had nothing to draw yet (the application's commit, or CoreAnimation's own
          work before the first GL call, came late)
  both    neither alone: render and start together
  render  first GL call to the frame's end; gpu-wait: the end-of-frame wait; start: previous end to begin

usage: python patch_pace.py EAGL_C   (after patch_quietlog.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int latency_lines;               /* boot-arg touch_lat=1: when every frame began and ended (see frame_end()) */
''', '''static int latency_lines;               /* boot-arg touch_lat=1: when every frame began and ended (see frame_end()) */
static int pace_lines;                  /* lavender: boot-arg glpace=1 - a pace line a second (patch_pace.py) */
static uint64_t pace_period = 16667;    /* lavender: boot-arg glpace_us - the panel period (patch_pace.py) */
''')
sub('''		latency_lines = strstr(arguments, "touch_lat=1") != NULL;
''', '''		latency_lines = strstr(arguments, "touch_lat=1") != NULL;
		pace_lines = strstr(arguments, "glpace=1") != NULL;     /* lavender: patch_pace.py */
		{
			const char *p = strstr(arguments, "glpace_us=");
			if (p != NULL && atoi(p + 10) > 1000) {
				pace_period = (uint64_t)atoi(p + 10);
			}
		}
''')
sub('''	e->frame_us += after - e->began;
''', '''	e->frame_us += after - e->began;
	if (pace_lines) {
		/* lavender (patch_pace.py): why frames are late, a line a second */
		static uint64_t win_start, prev_after;
		static unsigned n, late, missed, longf, gpuf, startf, bothf;
		static uint64_t render_sum, render_max, gpu_max, start_max;
		uint64_t render = after - e->began, gpu = waited - before;
		uint64_t start = prev_after != 0 && e->began > prev_after ? e->began - prev_after : 0;
		uint64_t gap = prev_after != 0 ? after - prev_after : 0;

		if (win_start == 0) {
			win_start = after;
		}
		if (after - win_start >= 1000000) {
			if (n >= 2) {
				say("redwood-gl: pace %u frames, %u late (%u periods missed): long %u (gpu %u), start %u, both %u; "
				    "render avg %llu max %llu us, gpu-wait max %llu us, start max %llu us\\n", n, late, missed, longf, gpuf,
				    startf, bothf, render_sum / n, render_max, gpu_max, start_max);
			}
			win_start = after;
			n = late = missed = longf = gpuf = startf = bothf = 0;
			render_sum = render_max = gpu_max = start_max = 0;
		}
		n++;
		render_sum += render;
		render_max = render > render_max ? render : render_max;
		gpu_max = gpu > gpu_max ? gpu : gpu_max;
		if (gap != 0 && gap < 1000000) {        /* (not across an idle stretch) */
			start_max = start > start_max ? start : start_max;
			if (2 * gap > 3 * pace_period) {
				late++;
				missed += (unsigned)((gap + pace_period / 2) / pace_period) - 1;
				if (render > pace_period) {
					longf++;
					gpuf += 2 * gpu > pace_period;
				} else if (2 * start > pace_period) {
					startf++;
				} else {
					bothf++;
				}
			}
		}
		prev_after = after;
	}
''')
open(path, 'w', newline='\n').write(s)
print('ok')
