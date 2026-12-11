r"""lavender: cameras, stage 2c - the front sensor too (patch 1393).

`lv:camraw f[MODE]` does for the front module what lv:camraw does for the main one: OV13855 on CCI bus 1
address 0x36 (chip id 0x00d855 at 0x300a), master clock mclk1 at 24 MHz, CSIPHY2 (0x0c826000, its timer
csi2phytimer 0x3060 / branch 0x3084, csiphy2 branch 0x3748) into CSID1 (CORE_CTRL_1 = PHY 2), ISPIF and VFE0
as before. Tables from /lib/libmmcamera_lavender_ov13855_{ofilm_i,sunny_ii}.so of the vendor partition (same
sensor description layout as the s5kgm1 libraries; 16-bit registers, 8-bit values): init 209 entries, modes 0
4224x3136 and 1 2112x1568 (default; 2640 bytes a line, 4.1 MB). The frame size of any mode now comes from the
library's out info. The main sensor's exposure / gain registers are not written for the front one (its
tables' own values stay).

usage: python mk_camraw3.py XNU_TREE   (after mk_camraw2.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static unsigned cam_res = 2, cam_mclk = 24;
''', '''static unsigned cam_res = 2, cam_mclk = 24;
static unsigned cam_front, cam_addr = 0x10;     /* lavender (mk_camraw3.py): 0 main S5KGM1, 1 front OV13855 */
static uint32_t cr_w = 2000, cr_h = 1500, cr_stride = 2504;
''')
sub('''	static const char *names[] = { "libmmcamera_lavender_s5kgm1_ofilm_i.so", "libmmcamera_lavender_s5kgm1_sunny_ii.so",
		                       "libmmcamera_lavender_s5kgm1_ofilm_iii.so" };
''', '''	static const char *rear[] = { "libmmcamera_lavender_s5kgm1_ofilm_i.so", "libmmcamera_lavender_s5kgm1_sunny_ii.so",
		                      "libmmcamera_lavender_s5kgm1_ofilm_iii.so" };
	static const char *front[] = { "libmmcamera_lavender_ov13855_ofilm_i.so", "libmmcamera_lavender_ov13855_sunny_ii.so",
		                       "libmmcamera_lavender_ov13855_ofilm_i.so" };
	const char **names = cam_front ? front : rear;
''')
sub('''strncmp((const char *)d + 8, "lavender_s5kgm1", 15) != 0) {''',
    '''strncmp((const char *)d + 8, cam_front ? "lavender_ov13855" : "lavender_s5kgm1", cam_front ? 16 : 15) != 0) {''')
sub('''	if (cam_res > 5 || !cam_table_at(''', '''	if (cam_res > (cam_front ? 1u : 5u) || !cam_table_at(''')
sub('''cam_init.n < 50 || cam_mode_tab.n < 50 ||''', '''cam_init.n < 50 || cam_mode_tab.n < 20 ||''')
sub('''		    cam_init.n, cam_res, cam_mode_tab.n, le16(o), le16(o + 2), le16(o + 4), le16(o + 6), cam_start.n, cam_stop.n);
''', '''		    cam_init.n, cam_res, cam_mode_tab.n, le16(o), le16(o + 2), le16(o + 4), le16(o + 6), cam_start.n, cam_stop.n);
		cr_w = le16(o);
		cr_h = le16(o + 2);
		cr_stride = (cr_w * 10 / 8 + 7) & ~7u;          /* RAW10, 8-byte lines */
''')
sub('''cci_write(1, 0x10, b, 4) : (b[2] = (uint8_t)val, cci_write(1, 0x10, b, 3));''',
    '''cci_write(1, cam_addr, b, 4) : (b[2] = (uint8_t)val, cci_write(1, cam_addr, b, 3));''')
sub('''#define RDI_W           2000u
#define RDI_H           1500u
#define RDI_STRIDE      2504u           /* 2000 px RAW10 = 2500 bytes, 8-byte lines */
''', '''#define RDI_W           cr_w            /* (the mode's, mk_camraw3.py) */
#define RDI_H           cr_h
#define RDI_STRIDE      cr_stride
''')
# CSIPHY 1 or 2
sub('''	if (cr_phy == 0) {
		cr_phy = ml_io_map(CSIPHY1_PA, 0x1000);
''', '''	static vm_offset_t phys[2];
	if (phys[cam_front] == 0) {
		phys[cam_front] = ml_io_map(CSIPHY1_PA + 0x1000u * cam_front, 0x1000);
	}
	cr_phy = phys[cam_front];
	if (cr_csid == 0) {
''')
sub('''static const struct {
	uint32_t off;
	const char *name;
} cr_branches[] = {''', '''static struct {
	uint32_t off;
	const char *name;
} cr_branches[] = {''')
sub('''	ok = cam_rcg(0x3100, 0x505, "csi1") && cam_rcg(0x3030, 0x505, "csi1phytimer")''', '''	cr_branches[2].off = cam_front ? 0x3084 : 0x3054;       /* the PHY's timer and clock */
	cr_branches[3].off = cam_front ? 0x3748 : 0x3744;
	ok = cam_rcg(0x3100, 0x505, "csi1") && cam_rcg(cam_front ? 0x3060 : 0x3030, 0x505, "phytimer")''')
sub('''	(void)cam_rcg(0x3030, 0, "csi1phytimer");''', '''	(void)cam_rcg(cam_front ? 0x3060 : 0x3030, 0, "phytimer");''')
sub('''	wr(cr_csid, 0x400 + 0x008, 0x00020009);''', '''	wr(cr_csid, 0x400 + 0x008, ((cam_front ? 2u : 1u) << 17) | 9);       /* the PHY */''')
# the sensor
sub('''	if (cam_reg(1, 0x10, 0x0000, 2, 2, &id) != 0 || id != 0x08d1) {
		printf("LV CAM: the main sensor does not answer as S5KGM1 (id %04x)\\n", id);''',
    '''	if (cam_front ? (cam_reg(1, 0x36, 0x300a, 2, 3, &id) != 0 || id != 0x00d855) :
	    (cam_reg(1, 0x10, 0x0000, 2, 2, &id) != 0 || id != 0x08d1)) {
		printf("LV CAM: the %s sensor does not answer as expected (id %04x)\\n", cam_front ? "front" : "main", id);''')
sub('''cam_reg(1, 0x10, 0x0005, 2, 1, &fc[0]);''', '''cam_reg(1, cam_addr, 0x0005, 2, 1, &fc[0]);''')
sub('''cam_reg(1, 0x10, 0x0005, 2, 1, &fc[i]);''', '''cam_reg(1, cam_addr, 0x0005, 2, 1, &fc[i]);''')
sub('''cam_reg(1, 0x10, 0x0100, 2, 1, &mode);''', '''cam_reg(1, cam_addr, 0x0100, 2, 1, &mode);''')
sub('''int re = cci_write(1, 0x10, e, 4), rg = cci_write(1, 0x10, g, 4);''',
    '''int re = cam_front ? -1 : cci_write(1, 0x10, e, 4), rg = cam_front ? -1 : cci_write(1, 0x10, g, 4);''')
sub('''	bool rdi = cam_rdi != 0 && cam_res >= 2 && cam_rdi_on();''',
    '''	bool rdi = cam_rdi != 0 && (cam_front ? cam_res == 1 : cam_res >= 2) && cam_rdi_on();''')
sub('''(i == 2 && cam_mode && cam_mclk == 24 ? cam_mclk_24(''', '''(i == (cam_front ? 1u : 2u) && cam_mode && cam_mclk == 24 ? cam_mclk_24(''')
sub('''	printf("LV CAM: MMPLL10 %s (mode 0x%08x), mclk3 24 MHz\\n"''', '''	printf("LV CAM: MMPLL10 %s (mode 0x%08x), mclk%u 24 MHz\\n"''')
sub('''(cam_pll_was & 1) ? "was on" : "started", rd(cam_mmcc, MMPLL10));''', '''(cam_pll_was & 1) ? "was on" : "started", rd(cam_mmcc, MMPLL10),
	    cam_front ? 1u : 3u);''')
sub('''	if (*arg >= '0' && *arg <= '5' && cam_res != (unsigned)(*arg - '0')) {
		cam_res = (unsigned)(*arg - '0');
''', '''	unsigned front = *arg == 'f', res = front ? 1 : 2;
	arg += front;
	if (*arg >= '0' && *arg <= '5') {
		res = (unsigned)(*arg - '0');
	}
	if (cam_res != res || cam_front != front) {
		cam_res = res;
		cam_front = front;
		cam_addr = front ? 0x36 : 0x10;
''')
sub('''the main camera streams for a second, mode %u, mclk %u MHz (mk_camraw1.py)\\n", cam_res, cam_mclk);''',
    '''the %s camera streams for a second, mode %u, mclk %u MHz (mk_camraw1.py)\\n", cam_front ? "front" : "main",
	    cam_res, cam_mclk);''')
open(path, 'w', newline='').write(s)
print('mk_camraw3: ok')
