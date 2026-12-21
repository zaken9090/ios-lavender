"""lavender: the ISP's tick stays even while it follows the sensor (patch 1575).

1569 set each tick from the last sensor frame's time. No frame went out twice any more, but the ticks (and so the frames' time
stamps) were no longer evenly apart, and CMCapture drops a preview frame stamped less than ~15.8 ms after the one before (see
mk_ispstamp.py): Slo-mo's preview fell from 60.0 to 45-47 frames a second on the screen (SWEET FPS), which the ISP's own counters
did not show. Now the timer keeps its even period and its phase is moved towards "lv_isp_lock_us after the sensor's frame" by an
eighth of the error, at most lv_isp_slew_us (100) a tick. A new or late chain of ticks starts at once, as before 1569.

usage: python mk_isppll.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''	static uint32_t lock = 1, lock_us = 2000, parsed;
''', '''	static uint32_t lock = 1, lock_us = 2000, slew_us = 100, parsed;
''')
sub('''		(void)PE_parse_boot_argn("lv_isp_lock_us", &lock_us, sizeof(lock_us));
	}
''', '''		(void)PE_parse_boot_argn("lv_isp_lock_us", &lock_us, sizeof(lock_us));
		(void)PE_parse_boot_argn("lv_isp_slew_us", &slew_us, sizeof(slew_us));
	}
''')
sub('''		uint64_t m = 0, t;
		nanoseconds_to_absolutetime((uint64_t)lock_us * 1000, &m);
		t = sq != s_vfe_lastseq ? now + 1 : w + period + m;    /* a frame waiting: at once */
		if (t > now) {
			next = t;
		}
''', '''		/* lavender (mk_isppll.py): an even period, its phase moved a little a tick (uneven stamps lose preview frames) */
		uint64_t m = 0, most = 0;
		nanoseconds_to_absolutetime((uint64_t)lock_us * 1000, &m);
		nanoseconds_to_absolutetime((uint64_t)slew_us * 1000, &most);
		if (next > now + 1) {
			int64_t e = (int64_t)(next - (w + m)) % (int64_t)period;       /* how long after the wanted moment */
			if (e > (int64_t)(period / 2)) {
				e -= (int64_t)period;
			} else if (e < -(int64_t)(period / 2)) {
				e += (int64_t)period;
			}
			int64_t d = -e / 8;
			d = d > (int64_t)most ? (int64_t)most : d < -(int64_t)most ? -(int64_t)most : d;
			if ((int64_t)(next - now) + d > 0) {
				next = (uint64_t)((int64_t)next + d);
			}
		}
''')
sub('''	uint32_t sq = 0;
	const uint64_t w = lock ? lv_cam_vfe_when(&sq) : 0;''', '''	uint32_t sq = 0;                        /* (which frame it was: not needed here) */
	const uint64_t w = lock ? lv_cam_vfe_when(&sq) : 0;''')
open(p, 'w', newline='\n').write(s)
print('mk_isppll: ok')
