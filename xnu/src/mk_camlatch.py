"""lavender: the SWEET CAM line counts the panel's own frames.

The line (mk_camgaps.py) took the last vsync tick as a swap's moment. The tick is a timer some hundred microseconds
after the panel's frame start (sweetfb_lock_us), so swaps that arrive about then fell on either side of it by chance,
whichever frame really took them. Now: the panel frame start that latches what is flushed at the swap's time.

usage: python mk_camlatch.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, subs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (rel, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('iokit/Kernel/arm/SweetFramebuffer.cpp', [
    ('''static uint64_t sweet_fps_tick;         /* mach time of the last vsync tick (SWEET FPS) */
''', '''static uint64_t sweet_fps_tick;         /* mach time of the last vsync tick (SWEET FPS) */
static uint32_t lv_lock_us_now;         /* lavender (mk_camlatch.py): the tick comes this long after the panel's frame start */
'''),
    ('''		if (lock_us == 0 || lock_us > 12000) {
			lock_us = 300;
		}
	}
''', '''		if (lock_us == 0 || lock_us > 12000) {
			lock_us = 300;
		}
		lv_lock_us_now = lock_us;       /* (mk_camlatch.py) */
	}
'''),
    ('''static void
lv_cam_gaps(uint32_t id)
{
''', '''/* lavender (mk_camlatch.py): the panel frame start that latches what is flushed at t (the vsync tick follows the panel) */
static uint64_t
lv_latch_after(uint64_t t)
{
	AppleCLCD *fb = sweet_cons_fb;
	const uint64_t tick = sweet_fps_tick;
	uint64_t p = 0, l = 0;
	if (fb == NULL || tick == 0 || !fb->fVLock || fb->fPanelUS == 0 || lv_lock_us_now == 0) {
		return tick != 0 ? tick : t;
	}
	nanoseconds_to_absolutetime((uint64_t)fb->fPanelUS * 1000, &p);
	nanoseconds_to_absolutetime((uint64_t)lv_lock_us_now * 1000, &l);
	const uint64_t s = tick - l;            /* the panel's frame start before that tick */
	return t <= s || p == 0 ? s : s + ((t - s) / p + 1) * p;
}

static void
lv_cam_gaps(uint32_t id)
{
'''),
    ('''	const uint64_t now = sweet_fps_tick != 0 ? sweet_fps_tick : mach_absolute_time();
	uint64_t gap = 0, ns = 0;
	if (last != 0 && now >= last) {
''', '''	const uint64_t now = lv_latch_after(mach_absolute_time());       /* (mk_camlatch.py) */
	uint64_t gap = 0, ns = 0;
	if (last != 0 && now >= last) {
'''),
])
print('ok')
