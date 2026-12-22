"""lavender: a camera or video picture that comes just before the panel's frame start waits for the next one
(lv_cam_hold_us, default 4500).

CoreAnimation shows a camera preview or video picture at the refresh its display time names: a timer wakes the
render server a quarter of a refresh before it. On an iPhone the swap is in the display driver well before the
panel takes the frame. Here the wake, the render and the swap bring it to the kernel 12-16 ms after the vsync tick,
the presenter needs 1-3 ms more, and the MDP's flush fell within a millisecond or two of the panel's frame start,
before or after it by chance: the picture was shown at that refresh or at the next one. Photo and Video: 16-48 %
of the gaps between pictures were pairs of one and three refreshes instead of two and two; Slo-mo (60 pictures a
second): a quarter of the pictures replaced before the panel showed them.

The presenter now looks at the time left to the panel's next frame start when a swap brings a new 4:2:0 picture:
less than lv_cam_hold_us, and it waits until that start is past, so the picture is always taken by the frame
after. Other swaps (the interface drawn by the GPU) go on as before. lv:camhold US changes it at run time.

usage: python mk_camhold.py XNU_TREE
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
    ('''void
AppleCLCD::showDirect(const uint8_t *rec, SweetSurface **heldIn)
{
''', '''/*
 * lavender (mk_camhold.py): a swap with a new 4:2:0 picture (camera preview, video) that the presenter gets less than
 * lv_cam_hold_us before the panel's frame start waits until that start is past: flushed now, it would be taken by
 * this frame or the next by chance.
 */
static uint32_t lv_cam_hold_us = ~0u;
extern "C" void lv_fb_cam_hold(uint32_t us);
void
lv_fb_cam_hold(uint32_t us)
{
	lv_cam_hold_us = us <= 12000 ? us : 12000;
	IOLog("SWEET FB: a new camera or video picture waits for the panel's next frame when %u us or less are left to its start\\n",
	    lv_cam_hold_us);
}

static void
lv_cam_hold(AppleCLCD *fb, SweetSurface **held)
{
	static uint32_t was, all, waited;
	uint32_t id = 0;
	if (lv_cam_hold_us == ~0u) {
		uint32_t us = 4500;
		PE_parse_boot_argn("lv_cam_hold_us", &us, sizeof(us));
		lv_fb_cam_hold(us);
	}
	for (int i = 0; i < 4 && id == 0; i++) {
		if (held[i] != NULL && (held[i]->pixelFormat == 0x34323076u || held[i]->pixelFormat == 0x34323066u)) {
			id = held[i]->id;
		}
	}
	if (id == 0 || id == was) {
		return;
	}
	was = id;
	const uint64_t tick = sweet_fps_tick;
	if (lv_cam_hold_us == 0 || tick == 0 || !fb->fVLock || fb->fPanelUS == 0 || lv_lock_us_now == 0) {
		return;
	}
	uint64_t p = 0, l = 0, g = 0, a = 0;
	nanoseconds_to_absolutetime((uint64_t)fb->fPanelUS * 1000, &p);
	nanoseconds_to_absolutetime((uint64_t)lv_lock_us_now * 1000, &l);
	nanoseconds_to_absolutetime((uint64_t)lv_cam_hold_us * 1000, &g);
	nanoseconds_to_absolutetime(300 * 1000, &a);
	const uint64_t now = mach_absolute_time(), s = tick - l;        /* (the panel's frame start before that tick) */
	all++;
	if (now > s && p != 0) {
		const uint64_t next = s + ((now - s) / p + 1) * p;
		if (next - now < g) {
			clock_delay_until(next + a);
			waited++;
		}
	}
	if (all % 1800 == 0) {
		IOLog("SWEET FB: %u of %u camera or video pictures waited for the panel's next frame\\n", waited, all);
		waited = 0;
		all = 0;
	}
}

void
AppleCLCD::showDirect(const uint8_t *rec, SweetSurface **heldIn)
{
'''),
    ('''		uint64_t waited = mach_absolute_time(), wns = 0;  /* (present waits for the GPU too) */
		present(rec);
''', '''		lv_cam_hold(this, held);                /* lavender (mk_camhold.py) */
		uint64_t waited = mach_absolute_time(), wns = 0;  /* (present waits for the GPU too) */
		present(rec);
'''),
])

patch('bsd/dev/sweet_usb.c', [
    ('''	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
''', '''	} else if (strncmp(cmd, "lv:camhold ", 11) == 0) {      /* lavender (mk_camhold.py) */
		extern void lv_fb_cam_hold(uint32_t us);
		int us = -1;
		if (ud_numbers(cmd + 11, &us, 1) == 1 && us >= 0) {
			lv_fb_cam_hold((uint32_t)us);
		}
	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
'''),
])
print('ok')
