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
for a, b in (('''		wr(v, 0x400, 1);
		if (!cam_irq_wait(v, 0x070, 1u << 8, 20)) {''', '''		wr(v, 0x400, (fe_how & 1) == 0);
		if ((fe_how & 1) == 0 && !cam_irq_wait(v, 0x070, 1u << 8, 20)) {'''),
    ('''		wr(v, 0x400, 0);
		wr(v, 0x018, 0x3e7);''', '''		wr(v, 0x400, 0);
		wr(v, 0x018, (fe_how & 2) ? 0 : FE_RST);'''),
    ('''	if (v != 0) {
		(void)rd(v, 0);                 /* every''', '''	if (fe_how & 8) {
		wr(cr_vbif, 0x004, rd(cr_vbif, 0x004) & ~1u);
	}
	if (fe_how & 16) {
		return;
	}
	if (v != 0) {
		(void)rd(v, 0);                 /* every'''),
    ('''	if (v != 0) {
		wr(v, 0x05c, 0x80000000u);''', '''	if (fe_how & 32) {
		IOSleep(4);
	}
	if (v != 0) {
		wr(v, 0x05c, 0x80000000u);'''),
    ('''	/* go */
''', '''	if (fe_how & 8) {
		wr(cr_vbif, 0x004, rd(cr_vbif, 0x004) | 1u);
	}
	/* go */
'''),
    ('''	(void)cam_rcg(0x3620, 0, "vfe1");''', '''	if (fe_how & 4) {
		wr(cam_mmcc, 0x3674, rd(cam_mmcc, 0x3674) | 1);
	}
	(void)cam_rcg(0x3620, 0, "vfe1");'''),
    ('''static bool
vq_on(vm_offset_t v)
{
''', '''static uint32_t fe_how;
#define FE_RST ((fe_how & 64) ? 0x3efu : (fe_how & 256) ? 0x3e3u : (fe_how & 512) ? 0x3ffu : 0x3e7u)
static bool
vq_on(vm_offset_t v)
{
	static bool warm;
	if (warm && (fe_how & 128)) {
		wr(v, 0x064, 0xffffffffu);
		wr(v, 0x068, 0xffffffffu);
		wr(v, 0x058, 1);
		return true;
	}
	warm = true;
'''),
    ('''	wr(v, 0x018, 0x3e7);                    /* not''', '''	wr(v, 0x018, FE_RST);                    /* not'''),
    ('''		fe_n = fe_camif = 0;''', '''		fe_n = fe_camif = fe_how = 0;
	} else if (o == 3) {
		fe_how = v;''')):
    assert s.count(a) == 1, a
    s = s.replace(a, b)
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
