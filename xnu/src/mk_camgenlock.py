"""lavender: the sensor's frames in step with the panel's (patch 1584; lv_cam_genlock, lv_cam_genlock_us).

The sensor ran on its own clock, about 0.1 % off the panel's: the moment a frame reached iOS walked through a whole
refresh every ~9 s at 30 frames a second. Each time it passed the frame tick's or the render server's own sampling
moments a sensor frame was taken twice or skipped and a preview picture was shown twice (Slo-mo: 11 such ticks and 3
repeated pictures in 45 s; none with the lock).

The live loop now measures, at every start of frame, how long after the panel's last vsync tick it came, and makes
the next frames a few lines longer or shorter (the sensor's frame length register) so that this stays at
lv_cam_genlock_us. One eighth of the error a frame, 2 % of the frame at most; the exposure leaves that much room.
30, 60 and 120 frames a second only. lv:camphase US moves the wanted moment at run time (50000 or more: off).
(The uneven one/three gaps of the preview were not this: see mk_camhold.py.)

usage: python mk_camgenlock.py XNU_TREE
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
    ('''/* lavender (mk_m2sshown.py): is the surface on the panel? 1 pending, 2 shown, 4 replaced at the last vsync */
''', '''/* lavender (mk_camgenlock.py): the last vsync tick (mach time) and the panel's period */
extern "C" uint64_t lv_fb_vsync(uint32_t *period_us);
uint64_t
lv_fb_vsync(uint32_t *period_us)
{
	AppleCLCD *fb = sweet_cons_fb;
	*period_us = fb != NULL && fb->fVLock && fb->fPanelUS != 0 ? fb->fPanelUS : SWEET_FB_VSYNC_US;
	return sweet_fps_tick;
}

/* lavender (mk_m2sshown.py): is the surface on the panel? 1 pending, 2 shown, 4 replaced at the last vsync */
'''),
])

patch('bsd/dev/sweet_cam.c', [
    ('''/* lavender (mk_camfast2.py): a marker in the frame's last bytes; still there at frame done: not written whole */
''', '''/*
 * lavender (mk_camgenlock.py): the sensor's frames in step with the panel's. At a start of frame: how long after the
 * panel's last vsync tick it came, against the wanted moment (lv_cam_genlock_us; 120 frames a second: two to a panel
 * frame). The frame gets an eighth of the error shorter or longer (2 % at most), by the frame length register.
 * Returns the write's error.
 */
extern uint64_t lv_fb_vsync(uint32_t *period_us);       /* SweetFramebuffer.cpp */
static uint32_t cam_gl = 1, cam_gl_us = 8000, cam_gl_parsed, cam_gl_force, cam_gl_pus;
static int32_t cam_gl_e, cam_gl_trim;   /* the error (us, smoothed); the lines the frame has more now */
#define CAM_GL_ROOM(vts)        (cam_gl ? (vts) / 50 + 2 : 0)   /* lines the exposure leaves for a shorter frame */

void lv_cam_genlock_set(uint32_t us);
void
lv_cam_genlock_set(uint32_t us)
{
	cam_gl_parsed = 1;
	cam_gl = us < 50000;
	cam_gl_us = us < 50000 ? us : cam_gl_us;
	printf("LV CAM: genlock %s, a frame starts %u us after the panel's tick\\n", cam_gl ? "on" : "off", cam_gl_us);
}

static int
cam_genlock(uint32_t vts)
{
	if (!cam_gl_parsed) {
		cam_gl_parsed = 1;
		(void)PE_parse_boot_argn("lv_cam_genlock", &cam_gl, sizeof(cam_gl));
		(void)PE_parse_boot_argn("lv_cam_genlock_us", &cam_gl_us, sizeof(cam_gl_us));
	}
	const unsigned fps = cam_live_fps;
	if (vts < 200 || vts > 0x7000 || (fps != 30 && fps != 60 && fps != 120)) {
		return 0;
	}
	uint32_t pus = 0;
	const uint64_t v = lv_fb_vsync(&pus), now = mach_absolute_time();
	uint64_t ns = 0;
	int32_t want = 0;
	if (v != 0 && now >= v) {
		absolutetime_to_nanoseconds(now - v, &ns);
	}
	cam_gl_pus = pus;
	if (cam_gl && v != 0 && now >= v && ns < 100000000ull && pus >= 8000 && pus <= 20000) {
		const int32_t mod = (int32_t)(fps > 60 ? pus * 60 / fps : pus);
		int32_t e = (int32_t)((ns / 1000) % (uint32_t)mod) - (int32_t)(cam_gl_us % (uint32_t)mod);
		if (e > mod / 2) {
			e -= mod;
		} else if (e < -mod / 2) {
			e += mod;
		}
		/* smoothed (the loop sees a start of frame up to 2 ms late), but not across the wrap */
		cam_gl_e = (e - cam_gl_e > mod / 2 || cam_gl_e - e > mod / 2) ? e : cam_gl_e + (e - cam_gl_e) / 4;
		const int32_t line_ns = (int32_t)(1000000000u / fps / vts), most = (int32_t)(vts / 50);
		want = -cam_gl_e * 1000 / 8 / (line_ns > 0 ? line_ns : 1);      /* later than wanted: shorter frames */
		want = want > most ? most : want < -most ? -most : want;
	}
	if (!cam_gl_force && want - cam_gl_trim < 2 && cam_gl_trim - want < 2) {
		return 0;
	}
	cam_gl_force = 0;
	cam_gl_trim = want;
	const uint32_t n = (uint32_t)((int32_t)vts + want);
	uint8_t b[4] = { cam_front ? 0x38 : 0x03, cam_front ? 0x0e : 0x40, (uint8_t)(n >> 8), (uint8_t)n };
	return cci_write(1, cam_front ? 0x36 : 0x10, b, 4);
}

/* lavender (mk_camfast2.py): a marker in the frame's last bytes; still there at frame done: not written whole */
'''),
    ('''		cam_ev(exp, gain, ev, cam_live_vts - 16, &e, &g);
''', '''		cam_ev(exp, gain, ev, cam_live_vts - 16 - CAM_GL_ROOM(cam_live_vts), &e, &g);  /* (mk_camgenlock.py) */
'''),
    ('''	uint32_t vts = cam_live_vts, maxexp = vts - 16, target = 1000;
''', '''	uint32_t vts = cam_live_vts, maxexp = vts - 16 - CAM_GL_ROOM(vts), target = 1000;       /* (mk_camgenlock.py) */
'''),
    ('''	cam_live_up = 1;
''', '''	cam_live_up = 1;
	cam_gl_force = 1;                       /* (mk_camgenlock.py) the table's frame length is in the sensor */
	cam_gl_trim = 0;
'''),
    ('''			(void)cam_shot(lres, exp, gain, cr_bufs_pa[bprog]);
''', '''			(void)cam_shot(lres, exp, gain, cr_bufs_pa[bprog]);
			cam_gl_force = 1;               /* (mk_camgenlock.py) the mode's table came back */
			cam_gl_trim = 0;
'''),
    ('''			wr(cr_vfe, 0x0ac, (uint32_t)cr_bufs_pa[bprog]);
			wr(cr_vfe, 0x4ac, 2);
		}
		if (ae && (exp != cam_live_want_exp || gain != cam_live_want_gain)) {
''', '''			wr(cr_vfe, 0x0ac, (uint32_t)cr_bufs_pa[bprog]);
			wr(cr_vfe, 0x4ac, 2);
			werr |= cam_genlock(vts) << 16;         /* (mk_camgenlock.py) */
		}
		if (ae && (exp != cam_live_want_exp || gain != cam_live_want_gain)) {
'''),
    ('''			    nset, werr, re, rg);
		}
		IOSleep(2);
''', '''			    nset, werr, re, rg);
			if (cam_gl) {                   /* (mk_camgenlock.py) */
				printf("LV CAM: genlock: a frame starts %d us from the wanted moment (%u us after the panel's tick of "
				    "%u us), frame %+d lines of %u\\n", cam_gl_e, cam_gl_us, cam_gl_pus, cam_gl_trim, vts);
			}
		}
		IOSleep(2);
'''),
])

patch('bsd/dev/sweet_usb.c', [
    ('''	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
''', '''	} else if (strncmp(cmd, "lv:camphase ", 12) == 0) {     /* lavender (mk_camgenlock.py) */
		extern void lv_cam_genlock_set(uint32_t us);
		int us = -1;
		if (ud_numbers(cmd + 12, &us, 1) == 1 && us >= 0) {
			lv_cam_genlock_set((uint32_t)us);
		}
	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
'''),
])
print('ok')
