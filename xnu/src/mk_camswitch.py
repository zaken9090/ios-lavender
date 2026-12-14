r"""lavender: switching cameras takes the old camera's path down, not the new one's (patch 1437).

The iOS Camera's flip to the front camera started the OV13855 but no frame reached memory ("frames written 0,
overflow 315"); lv:camraw f right after a main-camera session failed the same way, while a cold front start (xnu 1393)
works. cam_rdi_on() found the path still set for the other camera (mk_camwarm.py) and called cam_rdi_off() - after
cam_front had already been switched: the CSIPHY lanes and the PHY timer it turned off were the new camera's, and the
main camera's CSIPHY kept its lanes on. Now the old path goes down as the old camera (its PHY, its timer clock), then
the new one is set from scratch.

usage: python mk_camswitch.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:80])
    s = s.replace(old, new)


rep('''	if (cr_path_up && cr_path_front != cam_front) {
		(void)cam_rdi_off();
	}''', '''	if (cr_path_up && cr_path_front != cam_front) {
		/* lavender (mk_camswitch.py): the other camera's path goes down as that camera (its PHY, its timer clock) */
		unsigned now = cam_front, old = cr_path_front & 1;
		if (phys[old] == 0) {
			phys[old] = ml_io_map(CSIPHY1_PA + 0x1000u * old, 0x1000);
		}
		cam_front = old;
		cr_phy = phys[old];
		if (cr_phy != 0) {
			printf("LV CAM: rdi: the %s camera's path goes down first\\n", old ? "front" : "main");
			(void)cam_rdi_off();
		}
		cam_front = now;
		cr_phy = phys[now];
		cr_path_up = 0;
	}''')
open(path, 'w', newline='').write(s)
