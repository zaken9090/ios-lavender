"""lavender: a 60 frames/s camera keeps step with the display.

The ISP's frame clock and the display's refresh both run at 60 Hz, each on its own timer, so a Slo-mo session got whatever
phase it started with, and kept it for minutes. With a bad one CoreAnimation takes the new pictures at every second refresh:
35..45 of the 60 frames a second were shown, with the CPU half idle. The ISP's tick is now led to lv_isp_phase microseconds
after the display's, at most 0.4 ms a frame. lv_isp_phase=-1: free as before; -2 (a test): another millisecond every 2 s.

usage: python mk_ispphase.py XNU_TREE (after mk_m2slazy.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp', '''/* boot-arg sweetfb_nohold=1 (a test): frames on the panel are not marked in use */
''', '''/* lavender (mk_ispphase.py): the display's last refresh, for the camera's frame clock */
extern "C" uint64_t lv_fb_tick(void);
extern "C" uint64_t
lv_fb_tick(void)
{
	return sweet_fps_tick;
}

/* boot-arg sweetfb_nohold=1 (a test): frames on the panel are not marked in use */
''')
I = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
patch(I, '''	next = (next != 0 && next + 2 * period > now && next < now + period) ? next + period : now;
	if (next <= now) {
''', '''	next = (next != 0 && next + 2 * period > now && next < now + period) ? next + period : now;
	/* lavender (mk_ispphase.py) */
	static int32_t phase = -3;
	if (phase == -3) {
		phase = PHASE_DEFAULT;
		PE_parse_boot_argn("lv_isp_phase", &phase, sizeof(phase));
	}
	if (s_isp_fps == 60 && phase != -1) {
		const uint64_t tick = lv_fb_tick();
		uint64_t step = 0, at = 0;
		uint32_t us = (uint32_t)phase;
		if (phase == -2) {
			us = isp_ms() / 2000 % 17 * 1000;
			static uint32_t told = ~0u;
			if (told != us) {
				told = us;
				LOG("phase %u us after the display's tick", us);
			}
		}
		nanoseconds_to_absolutetime(400000, &step);
		nanoseconds_to_absolutetime(us * 1000ull, &at);
		if (tick != 0 && now - tick < 4 * period) {
			const int64_t p = (int64_t)period;
			int64_t e = (int64_t)(tick + at - next) % p;     /* how far the tick wanted is from this one */
			e = e > p / 2 ? e - p : e < -p / 2 ? e + p : e;
			e = e > (int64_t)step ? (int64_t)step : e < -(int64_t)step ? -(int64_t)step : e;
			next += (uint64_t)e;
		}
	}
	if (next <= now) {
'''.replace('PHASE_DEFAULT', '-1'))
patch(I, '''extern "C" void lv_isp_start(void);
''', '''extern "C" void lv_isp_start(void);
extern "C" uint64_t lv_fb_tick(void);           /* SweetFramebuffer.cpp (mk_ispphase.py) */
''')
print("ok")
