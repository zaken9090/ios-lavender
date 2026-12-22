"""lavender: the vsync stamps iOS gets are a little earlier than the tick (sweetfb_vsync_early_us).

CoreAnimation shows a camera or video picture at the refresh its display time names: a timer wakes the render server a
quarter of a refresh (4.2 ms) before that refresh, counted from the vsync stamps the display driver reports. On an
iPhone that is enough to render and swap before the panel takes the frame. Here the wake, the render and the swap
take 2-6 ms: the swap reached the kernel within 2 ms of the panel's frame start, on either side by chance, and the
picture was shown at that refresh or at the next one - pairs of one and three refreshes instead of two and two in
Photo, pictures replaced unseen at 60 a second (Slo-mo).

The stamps (the refresh's time and the presented time of the vsync notification) are now sweetfb_vsync_early_us
before the tick; the notification itself comes when it did. The render server's timer so wakes that much earlier
and its swap is in before the panel's frame start. lv:vsyncearly US changes it at run time.

usage: python mk_vsyncearly.py XNU_TREE
"""
import sys

tree = sys.argv[1]
DEFAULT = sys.argv[2] if len(sys.argv) > 2 else '0'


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
/* lavender (mk_vsyncearly.py): the stamps of the vsync notification are this long before the tick (mach units; ~0: not read) */
static uint64_t lv_vsync_early = ~0ull;
extern "C" void lv_fb_vsync_early(uint32_t us);
void
lv_fb_vsync_early(uint32_t us)
{
	uint64_t e = 0;
	nanoseconds_to_absolutetime((uint64_t)(us <= 12000 ? us : 12000) * 1000, &e);
	lv_vsync_early = e;
	IOLog("SWEET FB: vsync stamps %u us early\\n", us <= 12000 ? us : 12000);
}
'''),
    ('''	uint64_t values[6] = {
		(uint32_t)now, (uint32_t)(now >> 32),
		(uint32_t)now, (uint32_t)(now >> 32),
		(uint32_t)count, (uint32_t)(count >> 32),
	};
''', '''	if (lv_vsync_early == ~0ull) {          /* lavender (mk_vsyncearly.py) */
		uint32_t us = %s;
		PE_parse_boot_argn("sweetfb_vsync_early_us", &us, sizeof(us));
		lv_fb_vsync_early(us);
	}
	const uint64_t stamp = now - lv_vsync_early;
	uint64_t values[6] = {
		(uint32_t)stamp, (uint32_t)(stamp >> 32),
		(uint32_t)stamp, (uint32_t)(stamp >> 32),
		(uint32_t)count, (uint32_t)(count >> 32),
	};
''' % DEFAULT),
])

patch('bsd/dev/sweet_usb.c', [
    ('''	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
''', '''	} else if (strncmp(cmd, "lv:vsyncearly ", 14) == 0) {   /* lavender (mk_vsyncearly.py) */
		extern void lv_fb_vsync_early(uint32_t us);
		int us = -1;
		if (ud_numbers(cmd + 14, &us, 1) == 1 && us >= 0) {
			lv_fb_vsync_early((uint32_t)us);
		}
	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
'''),
])
print('ok')
