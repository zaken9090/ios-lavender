"""lavender: the other camera starts inside the running power session (patch 1581).

A switch between the back and the front camera was a whole power cycle: the old session parked the lens (~0.35 s of
small steps), cut the modules' rails and clocks, and only then the start of the other camera, which waited for that
("waited 385 ms for the last session to stop"), read its sensor library from the vendor partition again (~60 ms)
and brought everything up again (~45 ms). All the modules are powered in every session anyway.

Now a start of the other camera that finds the last session going down (stopped, in its standby or after it) leaves
a request and returns; the session's thread ends that camera's part without the power-down and runs the other camera
in the same session:
- the sensor libraries stay in memory once read (one per camera, ~0.8 MB each);
- leaving the back camera, the lens is not parked first: the front camera's live loop glides it to its rest, a step a
  pass, and switches the actuator off; coming back before that is done, the glide just turns round;
- the new sensor's clock goes to 24 MHz like at a start; its tables are written as at a start.
A session that nobody takes over ends as before (lens parked, rails off).

lv_cam_hot=0: a power cycle for every switch, as before.

usage: python mk_camhot.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (old[:70], s.count(old))
    s = s.replace(old, new)


# --- the libraries stay
sub('''static const char *cam_lib_name;         /* lavender (mk_cammod.py) */
''', '''static const char *cam_lib_name;         /* lavender (mk_cammod.py) */
/* lavender (mk_camhot.py): each camera's library, once read; cam_lib is NULL or the one of the camera selected */
static uint8_t *cam_lib_keep[2];
static uint64_t cam_lib_keep_size[2];
static const char *cam_lib_keep_name[2];
''')
sub('''	for (unsigned i = 0; cam_lib == NULL && i < 3; i++) {
		cam_lib = ce_file(names[i], &cam_lib_size);
		if (cam_lib != NULL) {
			printf("LV CAM: %s from the vendor partition, %llu bytes\\n", names[i], cam_lib_size);
			cam_lib_name = names[i];        /* (mk_cammod.py: the colour matrices when the maker is known) */
		}
	}
''', '''	if (cam_lib == NULL && cam_lib_keep[cam_front & 1] != NULL) {   /* (mk_camhot.py) */
		cam_lib = cam_lib_keep[cam_front & 1];
		cam_lib_size = cam_lib_keep_size[cam_front & 1];
		cam_lib_name = cam_lib_keep_name[cam_front & 1];
	}
	for (unsigned i = 0; cam_lib == NULL && i < 3; i++) {
		cam_lib = ce_file(names[i], &cam_lib_size);
		if (cam_lib != NULL) {
			printf("LV CAM: %s from the vendor partition, %llu bytes\\n", names[i], cam_lib_size);
			cam_lib_name = names[i];        /* (mk_cammod.py: the colour matrices when the maker is known) */
			cam_lib_keep[cam_front & 1] = cam_lib;          /* (mk_camhot.py) */
			cam_lib_keep_size[cam_front & 1] = cam_lib_size;
			cam_lib_keep_name[cam_front & 1] = cam_lib_name;
		}
	}
''')
sub('''	printf("LV CAM: the library's layout is not the one known\\n");
	kfree_data(cam_lib, (vm_size_t)cam_lib_size);
	cam_lib = NULL;
''', '''	printf("LV CAM: the library's layout is not the one known\\n");
	kfree_data(cam_lib, (vm_size_t)cam_lib_size);
	cam_lib = NULL;
	cam_lib_keep[cam_front & 1] = NULL;     /* (mk_camhot.py) */
''')
sub('''		if (cam_lib != NULL) {
			kfree_data(cam_lib, (vm_size_t)cam_lib_size);
			cam_lib = NULL;                 /* (the tables again, for the other mode) */
		}
''', '''		cam_lib = NULL;                 /* (the tables again, for the other mode; mk_camhot.py: the file is kept) */
''')

# --- the request, the lens that is still out
sub('''static uint64_t cam_tm[6];             /* lavender (mk_camtime.py) a camera start's steps */
''', '''static uint64_t cam_tm[6];             /* lavender (mk_camtime.py) a camera start's steps */
/*
 * lavender (mk_camhot.py): the other camera asked for while a session goes down. cam_sw: 0 none, 1 + front the
 * request, 0x10 too late (the session powers down). cam_park_owed: the back camera's lens is out still, the front
 * camera's live loop parks it.
 */
static volatile UInt32 cam_sw;
static volatile uint32_t cam_park_owed;
static uint32_t cam_hot = 1;
''')
sub('''	int bad = 0;
	if (cam_front || !cam_act_load()) {
		return;
	}
	for (unsigned i = 0; i < cam_act.ninit; i++) {
''', '''	int bad = 0;
	if (cam_front || !cam_act_load()) {
		return;
	}
	if (cam_live_af != 0xffffffffu) {       /* lavender (mk_camhot.py): out and powered still: the same power session */
		cam_park_owed = 0;
		cam_act_gliding = 1;
		printf("LV CAM: actuator: the lens is out still (code %u): it glides on from there\\n", cam_live_af);
		return;
	}
	for (unsigned i = 0; i < cam_act.ninit; i++) {
''')
sub('''	if (cam_front || !cam_act.ok || cam_live_af == 0xffffffffu) {
		return;
	}
''', '''	if ((cam_front && !cam_park_owed) || !cam_act.ok || cam_live_af == 0xffffffffu) {      /* (mk_camhot.py) */
		cam_park_owed = 0;
		return;
	}
	cam_park_owed = 0;
''')

# --- the live loop: ends for a request too; parks the other camera's lens
sub('''	while (cam_live_on) {
		uint32_t s0 = rd(cr_vfe, 0x06c), s1 = rd(cr_vfe, 0x070);
''', '''	while (cam_live_on && cam_sw == 0) {    /* (mk_camhot.py) */
		uint32_t s0 = rd(cr_vfe, 0x06c), s1 = rd(cr_vfe, 0x070);
''')
sub('''		uint32_t af = cam_live_want_af;
		if (cam_act_gliding && cam_act.ok && !cam_front) {
''', '''		if (cam_park_owed && cam_front && cam_act.ok && !cam_act_busy()) {
			/* lavender (mk_camhot.py): the back camera's lens to its rest, a step a pass; then the actuator off */
			const uint32_t at = cam_live_af;
			if (at == 0xffffffffu) {
				cam_park_owed = 0;
			} else if (at == 0) {
				uint8_t pb[2] = { (uint8_t)cam_act.init[0][0], (uint8_t)cam_act.init[0][1] };
				(void)cci_write(1, cam_act.addr, pb, 2);
				cam_live_af = 0xffffffffu;
				cam_park_owed = 0;
				printf("LV CAM: actuator: parked and off (the front camera runs, %u frames)\\n", done);
			} else {
				const uint32_t st = cam_act_slew != 0 && at > cam_act_slew ? cam_act_slew : at;
				werr |= cam_act_move(at - st) << 8;
			}
		}
		uint32_t af = cam_live_want_af;
		if (cam_act_gliding && cam_act.ok && !cam_front) {
''')
sub('''	cam_act_gliding = 0;                    /* (mk_camstart2.py) */
	cam_act_off();                          /* lavender (mk_af.py) */
	IOSleep(50);
''', '''	cam_act_gliding = 0;                    /* (mk_camstart2.py) */
	if (cam_sw != 0 && cam_sw != 0x10) {    /* lavender (mk_camhot.py): the other camera goes on in this session */
		if (!cam_front && cam_act.ok && cam_live_af != 0xffffffffu) {
			cam_park_owed = 1;              /* its live loop parks the lens */
		}
	} else {
		cam_act_off();                  /* lavender (mk_af.py) */
		IOSleep(50);
	}
''')

# --- the session's thread: the other camera in the same session
sub('''		if (cam_mode == 2) {
			cam_live_run();
		} else if (cam_mode) {
''', '''		if (cam_mode == 2) {
			for (;;) {
				cam_live_run();
				if (OSCompareAndSwap(0, 0x10, &cam_sw)) {
					break;
				}
				/* lavender (mk_camhot.py): the other camera was asked for meanwhile: the modules stay powered */
				const unsigned nf = (cam_sw - 1) & 1;
				cam_lib = NULL;
				cam_front = nf;
				cam_res = nf ? 1 : cam_live_fps_next > 90 ? 5 : cam_live_fps_next > 60 ? 4 : cam_live_fps_next > 30 ? 3 : 2;
				cam_addr = nf ? 0x36 : 0x10;
				cam_live_fps = nf ? 30 : 30 * (cam_res - 1);
				cam_live_seq = 0;
				cam_tm[0] = mach_absolute_time();
				if (cam_mclk == 24) {
					const uint32_t was = cam_pll_was;       /* (what the PLL was before the session) */
					(void)cam_mclk_24(mclk_rcg[nf ? 1 : 2]);
					cam_pll_was = was;
				}
				if (!cam_lib_load()) {
					cam_live_on = 0;
					cam_sw = 0x10;
					break;
				}
				cam_tm[1] = cam_tm[2] = mach_absolute_time();
				printf("LV CAM: live: the %s camera goes on in the same session\\n", nf ? "front" : "main");
				cam_sw = 0;
			}
			cam_act_off();                  /* (a lens still out: nobody took it over) */
		} else if (cam_mode) {
''')
sub('''	printf("LV CAM: done, the modules are off again (VIO left on)\\n");
	cam_busy = 0;
''', '''	printf("LV CAM: done, the modules are off again (VIO left on)\\n");
	cam_busy = 0;
	cam_sw = 0;                             /* (mk_camhot.py) */
''')

# --- the start
sub('''/* lavender (mk_camlive.py) */
void
lv_cam_live_start(unsigned front)
{
''', '''/*
 * lavender (mk_camhot.py): the last session is stopped and still powered, and the other camera is asked for: it goes
 * on in that session (true)
 */
static bool
cam_hot_take(unsigned front)
{
	static bool read;
	if (!read) {
		read = true;
		(void)PE_parse_boot_argn("lv_cam_hot", &cam_hot, sizeof(cam_hot));
	}
	if (cam_hot == 0 || cam_busy == 0 || cam_mode != 2 || cam_live_on || (front != 0) == (cam_front != 0) ||
	    !OSCompareAndSwap(0, 1 + (front != 0), &cam_sw)) {
		return false;
	}
	cam_live_seq = 0;
	OSMemoryBarrier();
	cam_live_on = 1;
	cam_linger_abort = 1;                   /* (its standby ends) */
	printf("LV CAM: live: the %s camera takes the session over\\n", front ? "front" : "main");
	return true;
}

/* lavender (mk_camlive.py) */
void
lv_cam_live_start(unsigned front)
{
''')
sub('''	(void)PE_parse_boot_argn("lv_cam_startwait_ms", &waitms, sizeof(waitms));
	if (cam_linger_take(front)) {
		return;
	}
	while (!OSCompareAndSwap(0, 1, &cam_busy)) {
		if (cam_linger_take(front)) {           /* (mk_lingerrace.py) */
			return;
		}
''', '''	(void)PE_parse_boot_argn("lv_cam_startwait_ms", &waitms, sizeof(waitms));
	if (cam_hot_take(front) || cam_linger_take(front)) {    /* (mk_camhot.py) */
		return;
	}
	while (!OSCompareAndSwap(0, 1, &cam_busy)) {
		if (cam_hot_take(front) || cam_linger_take(front)) {    /* (mk_lingerrace.py, mk_camhot.py) */
			return;
		}
''')
sub('''		cam_addr = front ? 0x36 : 0x10;
		if (cam_lib != NULL) {
			kfree_data(cam_lib, (vm_size_t)cam_lib_size);
			cam_lib = NULL;
		}
	}
	cam_mode = 2;
''', '''		cam_addr = front ? 0x36 : 0x10;
		cam_lib = NULL;                 /* (mk_camhot.py: the file is kept) */
	}
	cam_mode = 2;
''')
open(path, 'w', newline='\n').write(s)
print('ok')
