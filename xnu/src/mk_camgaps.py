"""lavender: how evenly the camera's pictures reach the panel (patch 1579).

The SWEET FPS line counts every frame of the screen; with a camera layer under the interface that is mostly the
interface. The camera's own pace is the layer's surface: each swap whose camera surface is another one than the swap
before is a new picture. With sweetfps=1 a line a second:

  SWEET CAM: N pictures in M ms; panel periods between them: one A, two B, three C, more D; E replaced unseen

A 30 a second camera on the 60 Hz panel is even when all are "two"; "one" + "three" pairs are a judder, "more" a stop,
"replaced unseen" a picture that another one followed within the same panel period. The times are those of the
panel's last refresh before the swap, so the gaps are whole periods.

usage: python mk_camgaps.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''/* VIG1 + the mixer for the 4:2:0 surface s, source rect a and logical rect b (swap record) */
''', r'''/*
 * lavender (mk_camgaps.py): the camera layer's pictures as the panel gets them: a swap whose camera surface is another
 * one, and the panel periods since the last such swap (sweetfps=1: the SWEET CAM line, once a second)
 */
static void
lv_cam_gaps(uint32_t id)
{
	static int on = -1;
	static uint32_t was, n, g[5];
	static uint64_t last, window;
	if (on < 0) {
		uint32_t v = 0;
		on = PE_parse_boot_argn("sweetfps", &v, sizeof(v)) && v != 0;
	}
	if (!on || id == was) {
		return;
	}
	was = id;
	const uint64_t now = sweet_fps_tick != 0 ? sweet_fps_tick : mach_absolute_time();
	uint64_t gap = 0, ns = 0;
	if (last != 0 && now >= last) {
		absolutetime_to_nanoseconds(now - last, &gap);
	}
	last = now;
	if (window == 0 || gap > 500000000ull) {
		window = now;
		n = g[0] = g[1] = g[2] = g[3] = g[4] = 0;
		return;
	}
	n++;
	g[gap < 8000000ull ? 4 : gap <= 25000000ull ? 0 : gap <= 42000000ull ? 1 : gap <= 58000000ull ? 2 : 3]++;
	absolutetime_to_nanoseconds(now - window, &ns);
	if (ns >= 1000000000ull) {
		IOLog("SWEET CAM: %u pictures in %llu ms; panel periods between them: one %u, two %u, three %u, more %u; "
		    "%u replaced unseen\n", n, ns / 1000000, g[0], g[1], g[2], g[3], g[4]);
		window = now;
		n = g[0] = g[1] = g[2] = g[3] = g[4] = 0;
	}
}

/* VIG1 + the mixer for the 4:2:0 surface s, source rect a and logical rect b (swap record) */
''')

sub('''			if (shown) {
				lv_cam_want = true;
''', '''			if (shown) {
				lv_cam_want = true;
				lv_cam_gaps(get32(rec, 0x54 + 4 * layer));       /* (mk_camgaps.py) */
''')
sub('''		lv_cam_want = true;
		memcpy(lv_cam_rec, rec, sizeof(lv_cam_rec));
		lv_cam_idx = cam;
''', '''		lv_cam_want = true;
		lv_cam_gaps(get32(rec, 0x54 + 4 * cam));        /* (mk_camgaps.py) */
		memcpy(lv_cam_rec, rec, sizeof(lv_cam_rec));
		lv_cam_idx = cam;
''')
open(path, 'w', newline='\n').write(s)
print('ok')
