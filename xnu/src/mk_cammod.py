"""lavender: which maker's camera module is fitted, and its sensors' bus at 400 kHz.

The vendor partition has the calibration of every maker's module, and the first one found was taken: O-Film's, while this
phone has Sunny's. The sensors' register tables are the same, the colour matrices are not. The module's own memory says who
made it (address 1: 1 Sunny, 7 O-Film).

The sensors' tables went out at 100 kHz, 5 bytes for every register: at 400 kHz, the speed these sensors are meant for, the
camera opens and changes its mode sooner. The lens actuator stays at 100 kHz.

usage: python mk_cammod.py XNU_TREE (after mk_lsc.py)
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''static void
cci_timing(void)
{
''', '''/* (mk_cammod.py) bus 1: 400 kHz for the sensors and the modules' memories, 100 kHz for the lens actuator */
static bool cci_slow = true;

static void
cci_speed(unsigned m, unsigned addr)
{
	const bool slow = m != 1 || (addr != 0x10 && addr != 0x36 && addr != 0x50 && addr != 0x51);
	if (m != 1 || slow == cci_slow) {
		return;
	}
	wr(cam_cci, CCI_M(1, 0x00), slow ? 0x00c900ae : 0x00260038);
	wr(cam_cci, CCI_M(1, 0x04), slow ? 0x00cc00e7 : 0x00280028);
	wr(cam_cci, CCI_M(1, 0x08), slow ? 0x001600a2 : 0x00160023);
	wr(cam_cci, CCI_M(1, 0x0c), slow ? 0xe3 : 0x3e);
	cci_slow = slow;
}

static void
cci_timing(void)
{
	cci_slow = true;
''')
sub('''	memcpy(b + 1, data, n);
	wr(cam_cci, CCI_Q(m, 0, 0x10), 1 | (addr << 4));
''', '''	memcpy(b + 1, data, n);
	cci_speed(m, addr);
	wr(cam_cci, CCI_Q(m, 0, 0x10), 1 | (addr << 4));
''')
sub('''{
	wr(cam_cci, CCI_Q(m, 1, 0x10), 1 | (addr << 4));
''', '''{
	cci_speed(m, addr);
	wr(cam_cci, CCI_Q(m, 1, 0x10), 1 | (addr << 4));
''')
sub('''	/* 400 kHz for this memory */
	wr(cam_cci, CCI_M(1, 0x00), 0x0014001c);
	wr(cam_cci, CCI_M(1, 0x04), 0x00150015);
	wr(cam_cci, CCI_M(1, 0x08), 0x000d0012);
	wr(cam_cci, CCI_M(1, 0x0c), 0x20);
''', '')
sub('''	cci_timing();
	for (uint32_t i = 1; i < LSC_LEN - 1; i++) {
''', '''	for (uint32_t i = 1; i < LSC_LEN - 1; i++) {
''')
# the maker
sub('''			cam_cc_load(names[i]);          /* (mk_ispccm.py) */
''', '''			cam_lib_name = names[i];        /* (mk_cammod.py: the colour matrices when the maker is known) */
''')
sub('''static bool
cam_lib_load(void)
{
''', '''static const char *cam_lib_name;         /* lavender (mk_cammod.py) */

static bool
cam_lib_load(void)
{
''')
sub('''static void
cam_lsc_load(void)
{
''', '''/* lavender (mk_cammod.py): the module's maker, from its memory; then that maker's colour matrices */
static void
cam_maker(void)
{
	static const char *const sunny[2] = { "libmmcamera_lavender_s5kgm1_sunny_ii.so", "libmmcamera_lavender_ov13855_sunny_ii.so" };
	static const char *const ofilm[2] = { "libmmcamera_lavender_s5kgm1_ofilm_i.so", "libmmcamera_lavender_ov13855_ofilm_i.so" };
	const unsigned f = cam_front & 1;
	uint32_t id = 0;

	if (cam_cc[f].state != 0 || cam_lib_name == NULL) {
		return;
	}
	if (cam_reg(1, f ? 0x50 : 0x51, 1, 2, 1, &id) != 0) {
		id = 0;
	}
	printf("LV CAM: the %s module's maker: %u (%s)\\n", f ? "front" : "main", id, id == 1 ? "Sunny" : id == 7 ? "O-Film" : "not known");
	cam_cc_load(id == 1 ? sunny[f] : id == 7 ? ofilm[f] : cam_lib_name);
	if (cam_cc[f].state != 1 && (id == 1 || id == 7)) {     /* no such file: the first one found, as before */
		cam_cc[f].state = 0;
		cam_cc_load(cam_lib_name);
	}
}

static void
cam_lsc_load(void)
{
''')
sub('''	cam_lsc_load();                         /* (mk_lsc.py) */
''', '''	cam_maker();                            /* (mk_cammod.py) */
	cam_lsc_load();                         /* (mk_lsc.py) */
''')
open(p, 'w', newline='\n').write(s)
print("ok")
