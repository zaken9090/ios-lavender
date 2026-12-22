"""lavender: the back camera's start does not wait for the lens, nor for the other camera's dead path (patch 1580).

A back camera start took 0.5 s between the sensor's tables and its stream (the front camera's: 0.13 s):
- the lens glided from its rest to the focus code before the stream was started (steps of lv_act_slew codes, each
  waiting for the actuator). Now the start only powers the actuator and puts the lens at its rest; the live loop glides
  it, a step a pass, while the first frames already come (iOS shows them blurred for its own 0.3 - 0.5 s anyway).
  lv_act_late=0: before the stream, as before.
- after the front camera, its raw path is taken down first. That asks the ISPIF to stop at the next frame boundary
  and waits for it up to 100 ms; the front sensor is off by then, no frame comes. Now that wait is lv_cam_deadwait
  ms (2); the resets that follow are the same. lv_cam_deadwait=100: as before.

The `LV CAM: start:` line gains the parts of "path": exposure, lens, raw path (and the other camera's path inside
it), stream on.

usage: python mk_camstart2.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (old[:70], s.count(old))
    s = s.replace(old, new)


# --- the time marks, the dead path's wait
sub('''static uint64_t cam_tm[6];             /* lavender (mk_camtime.py) a camera start's steps */
''', '''static uint64_t cam_tm[6];             /* lavender (mk_camtime.py) a camera start's steps */
static uint64_t cam_tp[3], cam_tdown;   /* lavender (mk_camstart2.py) the parts of "path"; the other camera's path down */
static bool cr_off_dead;                /* (mk_camstart2.py) cam_rdi_off for a path whose sensor is off */
''')
sub('''	ISPIF_CMD(8, 0);
	for (int i = 0; i < 100 && (rd(cr_ispif, 0x2d0) & 0xf) != 0xf; i++) {
		IOSleep(1);
	}
	wr(cr_vfe, 0xcec, 1);                                   /* write master 0 off */
''', '''	ISPIF_CMD(8, 0);
	int offwait = 100;
	if (cr_off_dead) {                      /* lavender (mk_camstart2.py): no frame boundary comes from a sensor that is off */
		offwait = 2;
		(void)PE_parse_boot_argn("lv_cam_deadwait", &offwait, sizeof(offwait));
	}
	for (int i = 0; i < offwait && (rd(cr_ispif, 0x2d0) & 0xf) != 0xf; i++) {
		IOSleep(1);
	}
	wr(cr_vfe, 0xcec, 1);                                   /* write master 0 off */
''')
sub('''		if (cr_phy != 0) {
			printf("LV CAM: rdi: the %s camera's path goes down first\\n", old ? "front" : "main");
			(void)cam_rdi_off();
		}
''', '''		if (cr_phy != 0) {
			printf("LV CAM: rdi: the %s camera's path goes down first\\n", old ? "front" : "main");
			const uint64_t td = mach_absolute_time();        /* (mk_camstart2.py) */
			cr_off_dead = true;
			(void)cam_rdi_off();
			cr_off_dead = false;
			cam_tdown = mach_absolute_time() - td;
		}
''')

# --- the lens: powered at the start, glided by the live loop
sub('''static uint32_t cam_act_slew = 16, cam_act_slew_us = 1000;
''', '''static uint32_t cam_act_slew = 16, cam_act_slew_us = 1000;
static uint32_t cam_act_late = 1;                        /* lavender (mk_camstart2.py) */
static volatile uint32_t cam_act_gliding;                /* the start's glide is the live loop's */
''')
sub('''	bad |= cam_act_move(0);                 /* (mk_actslew.py) from the rest, gliding */
	bad |= cam_act_glide(code);
	printf("LV CAM: actuator: on, lens at code %u (errors 0x%x)\\n", code, bad);
''', '''	PE_parse_boot_argn("lv_act_late", &cam_act_late, sizeof(cam_act_late));        /* (mk_camstart2.py) */
	bad |= cam_act_move(0);                 /* (mk_actslew.py) from the rest, gliding */
	if (cam_act_late != 0 && cam_act_slew != 0 && bad == 0) {
		cam_act_gliding = 1;            /* (mk_camstart2.py) the live loop glides it while the frames come */
		printf("LV CAM: actuator: on, the lens glides to code %u with the first frames\\n", code);
		return;
	}
	bad |= cam_act_glide(code);
	printf("LV CAM: actuator: on, lens at code %u (errors 0x%x)\\n", code, bad);
''')
sub('''		uint32_t af = cam_live_want_af;
		if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af && !cam_act_busy()) {   /* (mk_actwait.py) */
			werr |= cam_act_move(af) << 8;
		}
''', '''		uint32_t af = cam_live_want_af;
		if (cam_act_gliding && cam_act.ok && !cam_front) {
			/* lavender (mk_camstart2.py): the start's glide: a step of lv_act_slew codes a pass, towards the code asked for */
			const uint32_t to = af != 0xffffffffu ? af : 1u << (cam_act.bits - 1), at = cam_live_af;
			if (at == to || at == 0xffffffffu) {
				cam_act_gliding = 0;
				printf("LV CAM: actuator: the lens is at code %u after %u frames\\n", at, done);
			} else if (!cam_act_busy()) {
				const uint32_t d = at > to ? at - to : to - at, st = d < cam_act_slew ? d : cam_act_slew;
				werr |= cam_act_move(at > to ? at - st : at + st) << 8;
			}
		} else if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af && !cam_act_busy()) {   /* (mk_actwait.py) */
			werr |= cam_act_move(af) << 8;
		}
''')
# the glide ends with the session, whatever it reached
sub('''	cam_act_off();                          /* lavender (mk_af.py) */
	IOSleep(50);
''', '''	cam_act_gliding = 0;                    /* (mk_camstart2.py) */
	cam_act_off();                          /* lavender (mk_af.py) */
	IOSleep(50);
''')

# --- the line
sub('''	printf("LV CAM: live: the table's exposure 0x%x gain 0x%x; after ours (ae %u) 0x%x 0x%x; frame %u lines\\n", e0, g0, ae, e1, g1,
	    vts);
	cam_act_on();                           /* lavender (mk_af.py) */
''', '''	printf("LV CAM: live: the table's exposure 0x%x gain 0x%x; after ours (ae %u) 0x%x 0x%x; frame %u lines\\n", e0, g0, ae, e1, g1,
	    vts);
	cam_tp[0] = mach_absolute_time();       /* (mk_camstart2.py) */
	cam_act_on();                           /* lavender (mk_af.py) */
	cam_tp[1] = mach_absolute_time();
	cam_tdown = 0;
''')
sub('''	if (!cam_rdi_on()) {
		printf("LV CAM: live: no RDI path\\n");
		cam_act_off();
		return;
	}
	wr(cr_vfe, 0x0c4, 0xffffffffu);         /* every frame of the 32 (lv:camraw wrote one: 1 frame/s) */
''', '''	if (!cam_rdi_on()) {
		printf("LV CAM: live: no RDI path\\n");
		cam_act_gliding = 0;            /* (mk_camstart2.py) */
		cam_act_off();
		return;
	}
	cam_tp[2] = mach_absolute_time();       /* (mk_camstart2.py) */
	wr(cr_vfe, 0x0c4, 0xffffffffu);         /* every frame of the 32 (lv:camraw wrote one: 1 frame/s) */
''')
sub('''		printf("LV CAM: start: lib %llu, power %llu, sensor tables %llu, module data %llu, path %llu ms\\n", ms[0], ms[1], ms[2],
		    ms[3], ms[4]);
''', '''		printf("LV CAM: start: lib %llu, power %llu, sensor tables %llu, module data %llu, path %llu ms\\n", ms[0], ms[1], ms[2],
		    ms[3], ms[4]);
		{                               /* lavender (mk_camstart2.py) */
			uint64_t p[5];
			absolutetime_to_nanoseconds(cam_tp[0] - cam_tm[4], &p[0]);
			absolutetime_to_nanoseconds(cam_tp[1] - cam_tp[0], &p[1]);
			absolutetime_to_nanoseconds(cam_tp[2] - cam_tp[1], &p[2]);
			absolutetime_to_nanoseconds(cam_tdown, &p[3]);
			absolutetime_to_nanoseconds(cam_tm[5] - cam_tp[2], &p[4]);
			printf("LV CAM: start: of the path: exposure %llu, lens %llu, raw path %llu (the other camera's down %llu), "
			    "stream on %llu ms\\n", p[0] / 1000000, p[1] / 1000000, p[2] / 1000000, p[3] / 1000000, p[4] / 1000000);
		}
''')
open(path, 'w', newline='\n').write(s)
print('ok')
