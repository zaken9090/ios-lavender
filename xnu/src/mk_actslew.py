r"""lavender: the lens glides - no clicks from the autofocus actuator (patch 1447).

The user heard the lens move: at every camera start the actuator went from the spring rest to the code asked for
(500-700 of 1023) in one write, the park at stop stepped 64 codes every 4 ms and then dropped from 64 to 0, and every
AF move (a scan steps 64 codes, the return to the best code can be 900) was one jump. Each jump kicks the lens
against its spring: an audible tick.

Now the start and the park go in steps of at most lv_act_slew codes (default 16) lv_act_slew_us apart (default
1000): from the rest (0) up to the code, and down to 0. lv_act_slew=0: one write (the old moves). The AF's own
moves stay single writes: gliding them (tried, runs md1214i/j) tore frames and made the contrast AF measure a lens
still on its way - it rescanned every 2.5 s on a still scene (24 moves each), more noise than before.

usage: python mk_actslew.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''/* power-up writes, then the lens to the code asked for (or the middle) */
static void
cam_act_on(void)''', '''/*
 * lavender (mk_actslew.py): the lens to a code in steps of at most lv_act_slew codes, lv_act_slew_us apart (a jump
 * kicks the lens against its spring: a tick you hear)
 */
static uint32_t cam_act_slew = 16, cam_act_slew_us = 1000;

static int
cam_act_glide(uint32_t code)
{
	uint32_t at = cam_live_af;
	int bad = 0;
	if (cam_act_slew == 0 || at == 0xffffffffu) {
		return cam_act_move(code);
	}
	while (at != code && bad == 0) {
		uint32_t d = at > code ? at - code : code - at;
		uint32_t st = d < cam_act_slew ? d : cam_act_slew;
		at = at > code ? at - st : at + st;
		bad = cam_act_move(at);
		if (at != code && cam_act_slew_us != 0) {
			delay((int)cam_act_slew_us);
		}
	}
	return bad;
}

/* power-up writes, then the lens to the code asked for (or the middle) */
static void
cam_act_on(void)''')

sub('''	uint32_t code = cam_live_want_af != 0xffffffffu ? cam_live_want_af : 1u << (cam_act.bits - 1);
	bad |= cam_act_move(code);''', '''	uint32_t code = cam_live_want_af != 0xffffffffu ? cam_live_want_af : 1u << (cam_act.bits - 1);
	PE_parse_boot_argn("lv_act_slew", &cam_act_slew, sizeof(cam_act_slew));       /* (mk_actslew.py) */
	PE_parse_boot_argn("lv_act_slew_us", &cam_act_slew_us, sizeof(cam_act_slew_us));
	bad |= cam_act_move(0);                 /* (mk_actslew.py) from the rest, gliding */
	bad |= cam_act_glide(code);''')

sub('''	for (uint32_t c = cam_live_af; c > 64;) {
		c = c > 128 ? c - 64 : 64;
		(void)cam_act_move(c);
		IOSleep(4);
	}
	(void)cam_act_move(0);
	IOSleep(4);''', '''	if (cam_act_slew != 0) {
		(void)cam_act_glide(0);                 /* (mk_actslew.py) */
	} else {
		for (uint32_t c = cam_live_af; c > 64;) {
			c = c > 128 ? c - 64 : 64;
			(void)cam_act_move(c);
			IOSleep(4);
		}
		(void)cam_act_move(0);
	}
	IOSleep(4);''')


open(path, 'w', newline='').write(s)
