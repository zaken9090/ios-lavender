"""DIAG lv:fe OFF VAL (hex): VFE1's register before the start of each run; OFF 1: forget them; OFF 2: VAL = CAMIF commands too"""
import sys
p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
a = '''	/* go */
	const uint64_t t1 = mach_absolute_time();
'''
assert s.count(a) == 1
s = s.replace(a, '''	for (uint32_t i = 0; i < fe_n; i++) {
		wr(v, fe_o[i][0], fe_o[i][1]);
	}
	if (fe_n != 0) {
		wr(v, 0x080, 0x0c);
		wr(v, 0x4ac, 1);
	}
	if (fe_camif) {
		wr(v, 0x478, 4);
		wr(v, 0x478, 1);
	}
''' + a)
a = '''/* a: the raw frame's width, height, bytes a line; the picture's'''
assert s.count(a) == 1
s = s.replace(a, '''static uint32_t fe_o[32][2], fe_n, fe_camif;
void lv_fe_cmd(const char *arg);
void
lv_fe_cmd(const char *arg)
{
	char *e = NULL;
	const uint32_t o = (uint32_t)strtoul(arg, &e, 16), v = (uint32_t)strtoul(e, NULL, 16);
	if (o == 1) {
		fe_n = fe_camif = 0;
	} else if (o == 2) {
		fe_camif = v;
	} else if ((o & 3) == 0 && o < 0x1000 && fe_n < 32) {
		fe_o[fe_n][0] = o;
		fe_o[fe_n++][1] = v;
	}
	printf("LV VFE: lv:fe 0x%x = 0x%x, %u kept, camif %u\\n", o, v, fe_n, fe_camif);
}

''' + a)
open(p, 'w', newline='\n').write(s)
p = sys.argv[1] + '/bsd/dev/sweet_usb.c'
s = open(p, newline='').read()
a = '''	} else if (strncmp(cmd, "lv:poke ", 8) == 0) {
'''
assert s.count(a) == 1
s = s.replace(a, '''	} else if (strncmp(cmd, "lv:fe ", 6) == 0) {
		extern void lv_fe_cmd(const char *arg);
		lv_fe_cmd(cmd + 6);
''' + a)
open(p, 'w', newline='\n').write(s)
print('mk_fediag ok')
