"""lavender: the camera's frames with even times.

A frame was stamped when its picture was ready, and that moment shakes by a few milliseconds. CMCapture's frame rate governor
for the preview leaves out a frame that comes too soon after the last one: of 60 frames a second in Slo-mo every third was lost
(timeline of 100 frames: all those less than 15.85 ms after the one before, and no other). A sensor's own times are even. Now
the stamp goes on by whole frame periods and follows the moment of readiness slowly (1/16 of the difference a frame).
lv_isp_steady=0: as before.

usage: python mk_ispsteady.py XNU_TREE (after mk_m2slazy.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


I = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
patch(I, '''/* a moving pattern: luma bands that move every frame,''', '''/* lavender (mk_ispsteady.py): the time of a frame that is ready now, whole periods after the last one's */
static uint64_t
isp_steady(uint64_t now)
{
	static int on = -1;
	static uint64_t last;
	static uint32_t fps;
	if (on < 0) {
		int v = 1;
		PE_parse_boot_argn("lv_isp_steady", &v, sizeof(v));
		on = v;
	}
	uint64_t p = 0;
	nanoseconds_to_absolutetime(1000000000ull / (s_isp_fps ? s_isp_fps : 30), &p);
	if (on == 0 || last == 0 || fps != s_isp_fps || now <= last || now - last > 8 * p) {
		fps = s_isp_fps;
		last = now;
		return now;
	}
	uint64_t n = (now - last + p / 2) / p;          /* frames since: 1, more when some were left out */
	n = n == 0 ? 1 : n;
	const uint64_t due = last + n * p;
	last = due + (uint64_t)((int64_t)(now - due) / 16);
	return last;
}

/* a moving pattern: luma bands that move every frame,''')
patch(I, '''				now = mach_absolute_time();    /* lavender (mk_ispfast.py): the time the frame is ready */
''', '''				now = isp_steady(mach_absolute_time());        /* lavender (mk_ispfast.py): the time the frame is ready */
''')
print("ok")
