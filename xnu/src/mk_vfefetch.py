"""lavender: photos developed by the hardware ISP, out of memory.

The photos (12 megapixels, the HDR series, bursts, dim light, the front camera, a photo while recording) were converted from
their raw frame by the CPU. The sensor sends the lines of its 12 megapixel mode faster than VFE0's pixel path takes them at
300 MHz (the line ends early for it: a CAMIF error on every frame), and that path makes the preview. The SoC has a second,
idle VFE, and its bus can read a raw frame from memory (the stock driver's fetch engine): VFE1 makes the picture at its own pace,
while the preview goes on. Same black level, lens shading, hot pixels, demosaic, colours and tones as the preview's.

The demosaic keeps the last 8 lines, the last one written is not good: the picture lacks 12 lines and as much of its width.
- 12 megapixels: into a buffer of the GPU pool that is there for this picture only; the noise reduction reads its four tiles
  straight from it; then enlarged into iOS's surface (4032 x 3024). No room in the pool: by the CPU.
- smaller ones: into a buffer, through the noise reduction and enlarged as before; turned for the front camera on the way.
Anything that does not fit, or a run that fails, goes by the CPU as before.

boot-arg: lv_vfe_still=0: by the CPU.

usage: python mk_vfefetch.py XNU_TREE (after mk_darkfade.py)
"""
import re
import sys


def load(f):
    return open(sys.argv[1] + f, newline='').read()


def save(f, s):
    open(sys.argv[1] + f, 'w', newline='\n').write(s)


def subs(f, s, pairs):
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:90])
        s = s.replace(a, b)
    return s


F = '/bsd/dev/sweet_cam.c'
s = load(F)
# the helpers of the pixel path get the unit they write to
s = subs(F, s, [
    ('''	static uint32_t t[2][LSC_N];
	const uint16_t *m =''', '''	static uint32_t tabs[2][2][LSC_N];
	uint32_t (*const t)[LSC_N] = tabs[big != 0];             /* (mk_vfefetch.py) */
	const uint16_t *m ='''),
    ('''vf_lsc(bool first)
{
''', '''vf_lsc(vm_offset_t vb, bool first, uint32_t big, uint32_t gw, uint32_t gh)
{
	static const uint32_t shot[11] = { 0x0b3c0000, 0x007f007f, 0xd000000f, 0x1000000f, 0, 0, 0, 0x20000000, 0x11002007, 0, 0 };
'''),
    ('''	const uint32_t cx = vf_lsc_cx, cy = vf_lsc_cy;
	const int32_t cell = cam_front ? 66 : 64, ox = cam_front ? 0 : 12, oy = cam_front ? 4 : 9;
''', '''	/* big: a stored frame, whole; 2: of 4000 x 3000 (cells of 128 x 128) */
	const uint32_t cx = big ? 0 : vf_lsc_cx, cy = big ? 0 : vf_lsc_cy;
	const int32_t cell = big == 2 ? 128 : cam_front ? 66 : 64, ox = big == 2 ? 24 : cam_front ? 0 : 12;
	const int32_t oy = big == 2 ? 18 : cam_front ? 4 : 9;
'''),
    ('''	vf_lsc_done = lsc_gen;
	vf_lsc_bank = first ? 0 : vf_lsc_bank ^ 1;
''', '''	uint32_t bank = 0;
	if (!big) {
		vf_lsc_done = lsc_gen;
		vf_lsc_bank = first ? 0 : vf_lsc_bank ^ 1;
		bank = vf_lsc_bank;
	}
'''),
    ('(int32_t)(cr_w / 2);\n', '(int32_t)(gw / 2);\n'),
    ('(int32_t)(cr_h / 2);\n', '(int32_t)(gh / 2);\n'),
    ('wr(cr_vfe, 0x6bc + 4 * i, cam_front ? front[i] : rear[i]);', 'wr(cr_vfe, 0x6bc + 4 * i, big == 2 ? shot[i] : cam_front ? front[i] : rear[i]);'),
    ('vf_dmi32(0x10e + 4 * vf_lsc_bank, LSC_N', 'vf_dmi32(0x10e + 4 * bank, LSC_N'),
    ('vf_dmi32(0x10f + 4 * vf_lsc_bank, LSC_N', 'vf_dmi32(0x10f + 4 * bank, LSC_N'),
    ('wr(cr_vfe, 0x6bc, 0x0b3c0000 | vf_lsc_bank << 16);', 'wr(cr_vfe, 0x6bc, 0x0b3c0000 | bank << 16);'),
    ('''vf_colour(void)
{
	const uint32_t gb = vf_gain_b << 16 | vf_gain_g;
	if (vf_hot_on() && vf_gain_g != 0 && vf_gain_r != 0 && vf_gain_b != 0) { ''',
     '''vf_colour(vm_offset_t vb, const int32_t ccm[9], uint32_t r, uint32_t g, uint32_t b)
{
	const uint32_t gb = b << 16 | g;
	if (vf_hot_on() && g != 0 && r != 0 && b != 0) { '''),
    ('vf_gain_r * 4096 / vf_gain_g);', 'r * 4096 / g);'),
    ('vf_gain_b * 4096 / vf_gain_g);', 'b * 4096 / g);'),
    ('vf_gain_g * 4096 / vf_gain_r);', 'g * 4096 / r);'),
    ('vf_gain_g * 4096 / vf_gain_b);', 'g * 4096 / b);'),
    ('wr(cr_vfe, 0x700, vf_gain_r);', 'wr(cr_vfe, 0x700, r);'),
    ('wr(cr_vfe, 0x710, vf_gain_r);', 'wr(cr_vfe, 0x710, r);'),
    ('(uint32_t)vf_ccm[i] & 0xfff);', '(uint32_t)ccm[i] & 0xfff);'),
])
for name, args in (('vf_dmi32', 1), ('vf_lin', 1), ('vf_gamma', 0), ('vf_convert', 1), ('vf_scaler', 1), ('vf_wm_addr', 1), ('vf_wm', 1),
                   ('vf_colour', None), ('vf_lsc', None)):
    m = re.search(r'^' + name + r'\((.*)\)\n\{\n(?:.*\n)*?\}\n', s, re.M)
    assert m, name
    old = m.group(0)
    new = old.replace('cr_vfe', 'vb')
    if args is not None:
        new = new.replace(name + '(' + m.group(1) + ')', name + '(vm_offset_t vb' + (', ' + m.group(1) if args else '') + ')', 1)
    new = re.sub(r'\b(vf_dmi32|vf_wm_addr)\((?!vm_)', r'\1(vb, ', new)
    assert s.count(old) == 1
    s = s.replace(old, new)


def calls(a, b):
    global s
    assert a in s, a
    s = s.replace(a, b)


i = s.index('\nvf_start(void)\n')
h, s = s[:i], s[i:]
calls('	vf_dmi32(0x116', '	vf_dmi32(cr_vfe, 0x116')
calls('	vf_dmi32(0x117', '	vf_dmi32(cr_vfe, 0x117')
calls('	vf_lin(256)', '	vf_lin(cr_vfe, 256)')
calls('	vf_gamma()', '	vf_gamma(cr_vfe)')
calls('	vf_colour();', '	vf_colour_live();')
calls('	vf_convert(vf_want_full)', '	vf_convert(cr_vfe, vf_want_full)')
calls('vf_lsc(true)', 'vf_lsc(cr_vfe, true, 0, cr_w, cr_h)')
calls('vf_lsc(false)', 'vf_lsc(cr_vfe, false, 0, cr_w, cr_h)')
calls('	vf_scaler(0x9ac', '	vf_scaler(cr_vfe, 0x9ac')
calls('	vf_wm(2', '	vf_wm(cr_vfe, 2')
calls('	vf_wm(3', '	vf_wm(cr_vfe, 3')
calls('	vf_wm_addr(', '	vf_wm_addr(cr_vfe, ')
s = h + s
s = subs(F, s, [
    ('''static void
vf_start(void)
''', '''static void
vf_colour_live(void)
{
	int32_t m[9];
	for (uint32_t i = 0; i < 9; i++) {
		m[i] = vf_ccm[i];
	}
	vf_colour(cr_vfe, m, vf_gain_r, vf_gain_g, vf_gain_b);
}

static void
vf_start(void)
'''),
    # the colour's numbers for both
    ('''void lv_cam_vfe_colour(const int32_t m[9], uint32_t wr_, uint32_t wb_, uint32_t dg);
void
lv_cam_vfe_colour(const int32_t m[9], uint32_t wr_, uint32_t wb_, uint32_t dg)
{
	static const unsigned p[3] = { 1, 2, 0 };       /* the VFE's order G B R */
	bool ch = false;
''', '''static void
vf_col_calc(const int32_t m[9], uint32_t dg, int32_t o[9])
{
	static const unsigned p[3] = { 1, 2, 0 };       /* the VFE's order G B R */
'''),
    ('''			v = v < -2048 ? -2048 : v > 2047 ? 2047 : v;
			if (vf_ccm[3 * i + j] != v) {
				vf_ccm[3 * i + j] = v;
				ch = true;
			}
		}
	}
''', '''			o[3 * i + j] = v < -2048 ? -2048 : v > 2047 ? 2047 : v;
		}
	}
}

void lv_cam_vfe_colour(const int32_t m[9], uint32_t wr_, uint32_t wb_, uint32_t dg);
void
lv_cam_vfe_colour(const int32_t m[9], uint32_t wr_, uint32_t wb_, uint32_t dg)
{
	int32_t o[9];
	bool ch = false;
	vf_col_calc(m, dg, o);
	for (unsigned i = 0; i < 9; i++) {
		if (vf_ccm[i] != o[i]) {
			vf_ccm[i] = o[i];
			ch = true;
		}
	}
'''),
    ('''	(void)cam_rcg(0x3600, 0, "vfe0");
	(void)cam_rcg(0x3100, 0, "csi1");
''', '''	vq_gone();                              /* (mk_vfefetch.py) */
	(void)cam_rcg(0x3600, 0, "vfe0");
	(void)cam_rcg(0x3100, 0, "csi1");
'''),
    ('''static void
cam_rdi_clk_off(void)
{
''', '''/*
 * lavender (mk_vfefetch.py): VFE1 is developing a frame: the camera's bus clocks wait for it
 */
static volatile uint32_t vq_busy;
static volatile bool vq_dead;                   /* it hung once */

static void
vq_gone(void)
{
	for (uint32_t t = 0; vq_busy != 0 && !vq_dead && t < 400; t++) {
		IOSleep(1);
	}
}

static void
cam_rdi_clk_off(void)
{
	vq_gone();
'''),
    ('''/*
 * lavender (mk_shot12.py): one raw frame of the back sensor's 4000x3000 mode.''', r'''/*
 * lavender (mk_vfefetch.py): VFE1 develops a raw frame in memory (RAW10 as the sensor sends it, whole 8-byte words a line):
 * NV12 of the same size less 8 lines, full range, Y and CbCr at y, c with ostride bytes a line. Nothing else uses VFE1. It is set
 * up from a reset each time.
 */
#define VFE1_PA         0x0ca14000u
static const struct {
	uint32_t off;
	const char *name;
} vq_branches[] = { { 0x3678, "vfe1_ahb" }, { 0x36ac, "vfe1" }, { 0x3708, "csi_vfe1" }, { 0x3724, "vfe1_stream" } };

/*
 * One reset, at its first use. A reset after a run lost one read of the bus for good: the 17th run, the 11th with its clocks off in
 * between, hung. Its clocks stay on (off and on again it was not itself), at the crystal's 19 MHz between the runs.
 */
static bool
vq_on(vm_offset_t v, bool *fresh)
{
	static bool up;
	if (up) {
		wr(v, 0x064, 0xffffffffu);
		wr(v, 0x068, 0xffffffffu);
		wr(v, 0x058, 1);
		*fresh = false;
		return cam_rcg(0x3620, 0x603, "vfe1");          /* 300 MHz */
	}
	bool ok = cam_rcg(0x3620, 0x603, "vfe1");
	wr(cam_mmcc, 0x3674, rd(cam_mmcc, 0x3674) & ~1u);       /* its power domain */
	for (int i = 0; i < 500 && !(rd(cam_mmcc, 0x3674) & (1u << 31)); i++) {
		delay(20);
	}
	ok = ok && (rd(cam_mmcc, 0x3674) & (1u << 31)) != 0;
	for (unsigned i = 0; ok && i < 4; i++) {
		ok = cam_branch(vq_branches[i].off, true, vq_branches[i].name);
	}
	if (!ok) {
		printf("LV VFE: VFE1 does not power up (0x%08x)\n", rd(cam_mmcc, 0x3674));
		return false;
	}
	delay(5);
	wr(v, 0x05c, 0x80000000u);
	wr(v, 0x060, 0);
	wr(v, 0x064, 0xffffffffu);
	wr(v, 0x068, 0xffffffffu);
	wr(v, 0x058, 1);
	wr(v, 0x018, 0x3e7);                    /* not what it shares with VFE0 */
	if (!cam_irq_wait(v, 0x06c, 1u << 31, 20)) {
		printf("LV VFE: VFE1 does not answer its reset (version 0x%08x)\n", rd(v, 0));
		return false;
	}
	wr(v, 0x064, 0xffffffffu);
	wr(v, 0x068, 0xffffffffu);
	wr(v, 0x058, 1);
	up = true;
	*fresh = true;
	return true;
}

/* a: the raw frame's width, height, bytes a line; the picture's bytes a line; white balance R, B and digital gain, 256ths */
bool lv_cam_develop(uint64_t raw, uint64_t y, uint64_t c, const uint32_t a[7], const int32_t m[9]);
bool
lv_cam_develop(uint64_t raw, uint64_t y, uint64_t c, const uint32_t a[7], const int32_t m[9])
{
	static vm_offset_t v;
	static int on = -1;
	const uint32_t w = a[0], h = a[1], oh = h - 8, words = a[2] / 8, ostride = a[3];
	const uint64_t t0 = mach_absolute_time();
	uint32_t s0 = 0, s1 = 0, t = 0;
	int32_t ccm[9];
	uint64_t ns;
	if (on < 0) {
		on = 1;
		(void)PE_parse_boot_argn("lv_vfe_still", &on, sizeof(on));
	}
	if (!on || (w & 15) != 0 || (h & 3) != 0 || h < 256 || w > 4096 || (a[2] & 7) != 0 || a[2] < w * 10 / 8 || (ostride & 15) != 0 || ostride < w ||
	    ((y | c | raw) & 7) != 0 || raw + (uint64_t)a[2] * h > 0xC0000000ull || y + (uint64_t)ostride * oh > 0xC0000000ull ||
	    c + (uint64_t)ostride * oh / 2 > 0xC0000000ull) {
		return false;
	}
	if (v == 0) {
		v = ml_io_map(VFE1_PA, 0x1000);
	}
	if (v == 0 || !OSCompareAndSwap(0, 1, &vq_busy)) {
		return false;
	}
	OSMemoryBarrier();
	if (vq_dead || !cam_live_up || cam_mmcc == 0) {
		vq_busy = 0;
		return false;
	}
	bool fresh = true;
	if (!vq_on(v, &fresh)) {
		vq_dead = true;
		return false;
	}
	static const uint32_t qos[8] = { 0xaaa5aaa5, 0xaaa5aaa5, 0xaaa5aaa5, 0xaa55aaa5, 0xaa55aa55, 0xaa55aa55, 0xaa55aa55, 0x0005aa55 };
	for (unsigned i = 0; i < 8; i++) {
		wr(v, 0x404 + 4 * i, qos[i]);
	}
	for (unsigned i = 0; i < 16; i++) {
		wr(v, 0x424 + 4 * i, 0xcccc1111);
	}
	wr(v, 0x464, 0x110);
	/* what comes in: the raw frame read by the bus; 32 clocks between the lines; the Bayer order */
	wr(v, 0x03c, 1u << 16 | 0x0c);
	wr(v, 0x084, 0x103);
	wr(v, 0x088, 1u << 20 | 1u << 16 | 1u << 12);           /* 10 bits, packed as MIPI does */
	wr(v, 0x050, 32u << 8 | 2u << 5 | (cam_front ? 2 : 1));
	wr(v, 0x308, h - 1);
	wr(v, 0x30c, (words - 1) << 16);
	wr(v, 0x310, words << 16 | (h - 1) << 2 | 3);
	wr(v, 0x314, (w - 1) << 16 | (h - 1));
	wr(v, 0x318, 0xf6543210u);
	wr(v, 0x334, 0xf);
	/* the same modules as the preview's (vf_start) */
	wr(v, 0x560, 1);
	wr(v, 0x564, 0x04000400);
	wr(v, 0x568, 0x04000400);
	wr(v, 0x56c, 0);
	wr(v, 0x570, 0);
	wr(v, 0x574, cam_front ? 0xca : 0x9c);
	wr(v, 0x578, cam_front ? 0x9c : 0xca);
	wr(v, 0x6f8, 0x100);
	if (fresh) {                            /* the tables that never change stay there */
		wr(v, 0x034, 0x4);
		wr(v, 0x02c, 0x200);
		vf_dmi32(v, 0x116, 64, NULL, 0x40000, 16);
		vf_dmi32(v, 0x117, 64, NULL, 0x40000, 16);
		wr(v, 0x02c, 0);
		wr(v, 0x034, 0);
		vf_lin(v, 256);
		vf_gamma(v);
	}
	vf_col_calc(m, a[6], ccm);
	vf_colour(v, ccm, (a[4] + (vf_tint ? 1 : 0)) / 2, 128, (a[5] + (vf_tint ? 1 : 0)) / 2);
	vf_convert(v, 1);
	wr(v, 0x040, (vf_lsc(v, true, w > 2600 ? 2 : 1, w, h) ? 0x706 : 0x606) | (vf_hot_on() ? 0x40 : 0));
	wr(v, 0x048, 0x2a);
	wr(v, 0x04c, 0x19);
	static const uint32_t ct[8] = { 0x400, 0, 0x4000000, 0, 0, 0x400, 0xffffff, 0 };
	for (uint32_t i = 0; i < 8; i++) {
		wr(v, 0x98c + 4 * i, ct[i]);
	}
	wr(v, 0xa14, 0xffffff);
	wr(v, 0xa18, 0);
	vf_scaler(v, 0x9ac, w, h, w, oh);
	wr(v, 0x484, (h - 1) << 16 | (w - 1));
	wr(v, 0x488, w - 1);
	wr(v, 0x48c, h - 1);
	wr(v, 0x494, 0);
	wr(v, 0x498, 0xffffffffu);
	wr(v, 0x49c, 0xffffffffu);
	wr(v, 0x47c, 0x40);
	for (uint32_t p = 0; p < 2; p++) {
		const uint32_t b = 0xa0 + 0x2c * (2 + p), rows = oh >> p;
		const uint64_t pa = p ? c : y;
		vf_wm(v, 2 + p, pa, w, rows, p ? 0x05500155 : 0x0300024c);
		wr(v, b + 0x08, (uint32_t)pa + ostride * rows);
		wr(v, b + 0x10, (uint32_t)pa + ostride * rows);
		wr(v, b + 0x20, (ostride / 16) << 16 | (rows - 1) << 2 | 3);
		wr(v, b + 0x24, 0xffffffffu);
	}
	wr(v, 0x094, 0x0035u << 16 | 0x0001);
	wr(v, 0x05c, 0x81000c1f);
	wr(v, 0x060, 0xffffffffu);
	wr(v, 0xcec, 2u << 4);
	wr(v, 0xcec, 2u << 6);
	wr(v, 0x080, 0x0c);
	wr(v, 0x4ac, 1);
	/* go */
	const uint64_t t1 = mach_absolute_time();
	wr(v, 0x2f4, (uint32_t)raw);
	wr(v, 0x080, 0x100000);
	wr(v, 0x080, 0x200000);
	for (t = 0; t < 150 && (s0 & 0xc00) != 0xc00; t++) {
		IOSleep(1);
		const uint32_t e0 = rd(v, 0x06c), e1 = rd(v, 0x070);
		wr(v, 0x064, e0);
		wr(v, 0x068, e1);
		wr(v, 0x058, 1);
		s0 |= e0;
		s1 |= e1;
	}
	const uint32_t viol = (s1 >> 7) & 1 ? rd(v, 0x07c) : 0;
	const uint64_t t2 = mach_absolute_time();
	const bool ok = (s0 & 0xc00) == 0xc00 && (s1 & 0xfe00) == 0;    /* both planes written, no overflow */
	if ((s0 & 0xc00) == 0xc00) {
		wr(v, 0xcec, 1u << 4);
		wr(v, 0xcec, 1u << 6);
		wr(v, 0x05c, 0);
		wr(v, 0x060, 0);
		(void)rd(v, 0x06c);             /* (the writes have arrived) */
		(void)cam_rcg(0x3620, 0, "vfe1");
		OSMemoryBarrier();
		vq_busy = 0;
	} else {
		/* it hangs: any order to it would be a bus error, a panic: left alone; photos go by the CPU from now on */
		printf("LV VFE: VFE1 hangs: not used any more\n");
		vq_dead = true;
	}
	uint64_t ns1;
	absolutetime_to_nanoseconds(t1 - t0, &ns);
	absolutetime_to_nanoseconds(t2 - t1, &ns1);
	printf("LV VFE: VFE1: raw %ux%u at 0x%llx -> 0x%llx %s (set up in %llu us, %llu us; status 0x%08x 0x%08x, violation %u)\n", w, h, raw, y,
	    ok ? "developed" : "FAILED", ns / 1000, ns1 / 1000, s0, s1, viol);
	return ok;
}

/*
 * lavender (mk_shot12.py): one raw frame of the back sensor's 4000x3000 mode.'''),
])
s = s.replace('''	vq_gone();                              /* (mk_vfefetch.py) */
	(void)cam_rcg(0x3600, 0, "vfe0");''', '''	(void)cam_rcg(0x3600, 0, "vfe0");''')
save(F, s)

F = '/iokit/Kernel/arm/LavenderNeon.cpp'
save(F, subs(F, load(F), [
    ('''bool
lv_neon_fit(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8])
{
''', '''bool
lv_neon_fit(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8])
{
	return lv_neon_fit_part(sy, sc, dy, dc, g, 0, 1);
}

/* (mk_vfefetch.py) rows k of n parts, each by a thread of its own; n 0: is it possible, and the tables (first of all) */
bool
lv_neon_fit_part(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8], uint32_t k0, uint32_t n)
{
'''),
    ('''bool lv_neon_fit(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8]);
''', '''bool lv_neon_fit(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8]);
bool lv_neon_fit_part(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8], uint32_t k0, uint32_t n);
'''),
    ('''	static uint8_t h[2][FIT_W + 16];
''', '''	static uint8_t ha[8][2][FIT_W + 16];
	uint8_t (*const h)[FIT_W + 16] = ha[k0 & 7];
'''),
    ('''		tdw = j.dw;
	}
	for (int c = 0; c < 2; c++) {
''', '''		tdw = j.dw;
	}
	for (int c = 0; n != 0 && c < 2; c++) {
'''),
    ('''		for (uint32_t v = 0; v < rows; v++, d += dbpr) {
''', '''		const uint32_t v0 = rows * k0 / n, v1 = rows * (k0 + 1) / n;
		d += (uint64_t)v0 * dbpr;
		for (uint32_t v = v0; v < v1; v++, d += dbpr) {
'''),
]))

F = '/iokit/Kernel/arm/LavenderIsp.cpp'
save(F, subs(F, load(F), [
    ('''isp_still_out(uint32_t w, uint32_t h, uint8_t *va, const struct sweet_surface_plane *yp, const struct sweet_surface_plane *cp)
''', '''isp_still_out(uint32_t w, uint32_t h, uint8_t *va, const struct sweet_surface_plane *yp, const struct sweet_surface_plane *cp, uint32_t uw)
'''),
    ('''	const uint32_t g[8] = { w, w, w, h, yp->bytesPerRow, cp->bytesPerRow, W, H };
''', '''	const uint32_t g[8] = { w, w, uw, h, yp->bytesPerRow, cp->bytesPerRow, W, H };   /* (mk_vfefetch.py) uw: its middle columns */
	const uint32_t ux = ((w - uw) / 2) & ~1u;
'''),
    ('''		if (!isp_still_out(W, H, fva, fyp, fcp)) {
''', '''		if (!isp_still_out(W, H, fva, fyp, fcp, W)) {
'''),
    # the enlargement on all the band threads
    ('''isp_band_timed(unsigned k)
{
	uint64_t ns;
	const uint64_t t0 = mach_absolute_time();
	isp_band(k);
''', '''isp_band_timed(unsigned k)
{
	uint64_t ns;
	const uint64_t t0 = mach_absolute_time();
	if (s_fit.on && s_fit.len != 0) {       /* (mk_vfefetch.py) */
		const uint32_t n = s_job.bands, part = (s_fit.len / n + 63) & ~63u, at = MIN(part * k, s_fit.len);
		sweet_dcache_flush((vm_offset_t)s_fit.s[0] + at, k + 1 == n ? s_fit.len - at : MIN(part, s_fit.len - at));
		return;
	}
	if (s_fit.on) {
		(void)lv_neon_fit_part(s_fit.s[0], s_fit.s[1], s_fit.d[0], s_fit.d[1], s_fit.g, k, s_job.bands);
		return;
	}
	isp_band(k);
'''),
    ('''/* ---- lavender (mk_shot12.py): the back sensor's 12 megapixels */
''', '''/* lavender (mk_vfefetch.py): the same, its rows on the conversion's band threads */
extern "C" bool lv_neon_fit_part(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8], uint32_t k, uint32_t n);
static struct {
	volatile bool on;
	const uint8_t *s[2];
	uint8_t *d[2];
	uint32_t g[8];
	uint32_t len;                   /* not 0: s[0], so many bytes: out of the caches */
} s_fit;

/* ---- lavender (mk_shot12.py): the back sensor's 12 megapixels */
'''),
    ('''	const bool fit = lv_neon_fit(p, p + n, va + yp->offset, va + cp->offset, g);
''', '''	const bool fit = isp_fit(p + ux, p + n + ux, va + yp->offset, va + cp->offset, g);
'''),
    ('''static bool
isp_still_out(''', '''static bool isp_fit(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8]);

static bool
isp_still_out('''),
    ('''static int
isp_fill_camera(SweetSurface *s)
{
''', '''/*
 * lavender (mk_vfefetch.py): the photo by the hardware ISP out of its raw frame in memory (lv_cam_develop); false: by the CPU.
 * g: the raw frame's width, height, bytes a line; digital gain; the part wanted: x, y, w, h (the small ones)
 */
extern "C" bool lv_cam_develop(uint64_t raw, uint64_t y, uint64_t c, const uint32_t a[7], const int32_t m[9]);
extern "C" uint64_t lv_cam_shot_pa(void);
extern "C" void topaz_gpu_pool_free(uint64_t pa, uint64_t size);
extern "C" void lv_cam_shot_free(void);

/* the job in s_fit by this thread and the conversion's; false: one of them did not come */
static bool
isp_fit_run(void)
{
	const uint32_t workers = s_band_threads;
	s_fit.on = true;
	s_job.bands = MIN(workers + 1, 8);
	s_job_done = 0;
	OSMemoryBarrier();
	IOLockLock(s_band_lock);
	s_job_gen++;
	IOLockWakeup(s_band_lock, (void *)&s_job_gen, false);
	IOLockUnlock(s_band_lock);
	isp_band_timed(0);
	AbsoluteTime end;
	clock_interval_to_deadline(300, kMillisecondScale, &end);
	IOLockLock(s_band_lock);
	while ((uint32_t)s_job_done < workers) {
		if (IOLockSleepDeadline(s_band_lock, (void *)&s_job_done, end, THREAD_UNINT) == THREAD_TIMED_OUT) {
			break;
		}
	}
	const uint32_t done = (uint32_t)s_job_done;
	IOLockUnlock(s_band_lock);
	s_fit.on = false;
	if (done < workers) {
		LOG("camera: the band threads did not finish (%u of %u): one band from now on", done, workers);
		s_band_threads = 0;
		return false;
	}
	return true;
}

static void
isp_flush(const uint8_t *va, uint32_t len)
{
	if (s_band_threads != 0 && len >= (1u << 20)) {
		s_fit.s[0] = va;
		s_fit.len = len;
		const bool ok = isp_fit_run();
		s_fit.len = 0;
		if (ok) {
			return;
		}
	}
	sweet_dcache_flush((vm_offset_t)va, len);
}

static bool
isp_fit(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8])
{
	if (s_band_threads == 0 || g[7] < 1024) {
		return lv_neon_fit(sy, sc, dy, dc, g);
	}
	if (!lv_neon_fit_part(sy, sc, dy, dc, g, 0, 0)) {       /* can it be done; the tables */
		return false;
	}
	s_fit.s[0] = sy;
	s_fit.s[1] = sc;
	s_fit.d[0] = dy;
	s_fit.d[1] = dc;
	memcpy(s_fit.g, g, sizeof(s_fit.g));
	return isp_fit_run() || lv_neon_fit(sy, sc, dy, dc, g);
}

/*
 * the noise reduction of the 12 megapixel picture where it is (at: its chroma): four tiles that overlap by at least 32; the CPP
 * works on one while the result of the one before it is put in place
 */
static void
isp_shot_tiles(uint8_t *p, uint64_t pa, uint32_t w, uint32_t h, uint32_t at, uint32_t dg)
{
	const uint32_t tw = (w / 2 + 32 + 15) & ~15u, th = (h / 2 + 32 + 3) & ~3u, n = tw * th;
	isp_cpp_bufs();
	if (!lv_cam_cpp_enabled() || s_cpp_va[0] == NULL || s_cpp_va[1] == NULL || n * 3 / 2 > ISP_CPP_BUF) {
		return;
	}
	if (s_cpp_when != 0) {
		s_cpp_when = 0;
		(void)lv_cam_cpp_end();
	}
	static uint32_t py, pc;
	if (pc == 0) {
		py = 75;
		pc = 200;
		PE_parse_boot_argn("lv_shot_y", &py, sizeof(py));
		PE_parse_boot_argn("lv_shot_c", &pc, sizeof(pc));
	}
	uint32_t good = 0;
	lv_cam_cpp_strength(py, pc, pc * 3 / 4);
	for (uint32_t i = 0; i < 2; i++) {
		sweet_dcache_flush((vm_offset_t)s_cpp_va[i], n * 3 / 2);
	}
	bool on = false;
	for (uint32_t k = 0; k <= 4; k++) {             /* k starts, k - 1 ends */
		const uint32_t j = k - 1;
		const bool got = on && lv_cam_cpp_end();
		on = false;
		if (k < 4) {
			const uint32_t x0 = (k & 1) ? w - tw : 0, y0 = (k & 2) ? h - th : 0, st[2] = { w, tw };
			const uint64_t o = s_cpp_pa[k & 1];
			const uint64_t pl[4] = { pa + (uint64_t)y0 * w + x0, pa + at + (uint64_t)(y0 / 2) * w + x0, o, o + n };
			sweet_dcache_flush((vm_offset_t)(p + (uint64_t)y0 * w), th * w);
			sweet_dcache_flush((vm_offset_t)(p + at + (uint64_t)(y0 / 2) * w), th / 2 * w);
			on = lv_cam_cpp_begin(pl, st, tw, th, dg);
		}
		if (!got) {
			continue;                       /* (that quarter stays as it is) */
		}
		good++;
		const uint8_t *out = s_cpp_va[j & 1];
		const uint32_t x0 = (j & 1) ? w - tw : 0, y0 = (j & 2) ? h - th : 0;
		const uint32_t cx = (j & 1) ? w / 2 - x0 : 0, cy = (j & 2) ? h / 2 - y0 : 0;
		sweet_dcache_flush((vm_offset_t)out, n * 3 / 2);
		for (uint32_t y = cy; y < cy + h / 2; y++) {
			memcpy(p + (uint64_t)(y0 + y) * w + x0 + cx, out + y * tw + cx, w / 2);
		}
		for (uint32_t y = cy / 2; y < (cy + h / 2) / 2; y++) {
			memcpy(p + at + (uint64_t)(y0 / 2 + y) * w + x0 + cx, out + n + y * tw + cx, w / 2);
		}
	}
	lv_cam_cpp_strength(100, 100, 100);
	if (good != 4) {
		LOG("shot: %u of 4 tiles of %ux%u through the CPP", good, tw, th);
	}
}

static bool
isp_develop_shot(SweetSurface *s, const uint32_t g[8])
{
	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	const uint32_t W = yp->width & ~15u, H = yp->height & ~1u, h = g[1] - 12, w = (uint32_t)((uint64_t)h * W / H) & ~1u;
	const uint32_t at = g[0] * (g[1] - 8) + 4096, len = at + g[0] * (g[1] - 8) / 2 + 4096, x = ((g[0] - w) / 2) & ~1u;
	uint8_t *va = (uint8_t *)s->kernelAddress();
	if (va == NULL || w > g[0] || s->pixelFormat != 0x34323066u) {
		return false;
	}
	void *nc = NULL;
	const uint64_t t0 = mach_absolute_time(), pa = topaz_gpu_pool_alloc(len, &nc);
	uint8_t *p = pa != 0 ? (uint8_t *)topaz_gpu_pool_cached(pa) : NULL;
	const uint32_t a[7] = { g[0], g[1], g[2], g[0], s_cam_wb_r, s_cam_wb_b, g[3] };
	bool ok = false;
	uint64_t t1 = t0, t2 = t0;
	if (p != NULL) {
		isp_flush(p, len);
		ok = lv_cam_develop(lv_cam_shot_pa(), pa, pa + at, a, s_isp_m);
		if (ok && s_series.on && s_series.i + 1 < s_series.of) {
			lv_cam_shot_free();
		}
		isp_flush(p, len);
	} else {
		LOG("shot: no room for the hardware ISP's picture");
	}
	if (ok) {
		t1 = t2 = mach_absolute_time();
		if (!s_series.on) {
			isp_shot_tiles(p, pa, g[0], h, at, g[3]);
			t2 = mach_absolute_time();
		}
		const uint32_t f[8] = { g[0], g[0], w, h, yp->bytesPerRow, cp->bytesPerRow, W, H };
		ok = isp_fit(p + x, p + at + x, va + yp->offset, va + cp->offset, f);
		isp_flush(p, len);        /* nothing of ours is left in the caches */
	}
	if (pa != 0) {
		topaz_gpu_pool_free(pa, len);
	}
	if (!ok) {
		return false;
	}
	isp_flush(va + yp->offset, (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	sweet_surface_touch(s);
	uint64_t ns0, ns1, ns2;
	absolutetime_to_nanoseconds(t1 - t0, &ns0);
	absolutetime_to_nanoseconds(t2 - t1, &ns1);
	absolutetime_to_nanoseconds(mach_absolute_time() - t2, &ns2);
	LOG("shot by the hardware ISP: developed in %llu us, the noise reduction %llu us, enlarged in %llu us", ns0 / 1000, ns1 / 1000, ns2 / 1000);
	return true;
}

static bool
isp_develop_still(SweetSurface *s, uint64_t raw, const uint32_t g[8], bool rot)
{
	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	const uint32_t oh = g[1] - 8, at = g[0] * oh + 4096, w = g[6];
	const uint32_t h = MIN(g[7], g[1] - 12 - g[5]) & ~3u;
	uint32_t uw = h == g[7] ? w : (uint32_t)((uint64_t)h * yp->width / yp->height) & ~1u;
	uw = MIN(uw, w);
	if (raw == 0 || s->pixelFormat != 0x34323066u || at + g[0] * oh / 2 > ISP_CPP_BUF) {
		return false;
	}
	const uint32_t a[7] = { g[0], g[1], g[2], g[0], s_cam_wb_r, s_cam_wb_b, g[3] };
	uint8_t *p = (uint8_t *)(uintptr_t)s_cpp_va[1];
	const uint64_t t0 = mach_absolute_time();
	sweet_dcache_flush((vm_offset_t)p, at + g[0] * oh / 2);
	if (!lv_cam_develop(raw, s_cpp_pa[1], s_cpp_pa[1] + at, a, s_isp_m)) {
		return false;
	}
	sweet_dcache_flush((vm_offset_t)p, at + g[0] * oh / 2);
	isp_darkfade(p, p + at, g[0], oh, true);
	struct sweet_surface_plane np[2];
	bzero(np, sizeof(np));
	np[0].width = np[0].bytesPerRow = np[1].bytesPerRow = w;
	np[0].height = h;
	np[1].width = w / 2;
	np[1].height = h / 2;
	np[1].offset = w * h;
	for (uint32_t y = 0; y < h; y++) {
		const uint32_t sy = g[5] + y;
		isp_row_out((uint8_t *)(uintptr_t)s_cpp_va[0], &np[0], &np[1], y, w, h, p + (uint64_t)sy * g[0] + g[4],
		    p + at + (uint64_t)(sy / 2) * g[0] + g[4], rot);
	}
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	uint8_t *va = (uint8_t *)s->kernelAddress();
	if (!isp_still_out(w, h, va, yp, cp, uw)) {
		return false;
	}
	sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	sweet_surface_touch(s);
	LOG("still by the hardware ISP: %ux%u of %ux%u in %llu us", uw, h, g[0], g[1], ns / 1000);
	return true;
}

static int
isp_fill_camera(SweetSurface *s)
{
'''),
    ('''	int64_t gg = (int64_t)dgain << 8, gr =''', '''	if (still || shot) {                    /* (mk_vfefetch.py) */
		const uint32_t g[8] = { rw, rh, rs, dgain, rx0, ry0, rwu & ~15u, rhu & ~3u };
		isp_colours(front != 0, full);
		if (shot ? isp_develop_shot(s, g) : isp_develop_still(s, rpa, g, front && s_front_rot != 0)) {
			return 128;
		}
	}
	int64_t gg = (int64_t)dgain << 8, gr ='''),
]))
F = '/bsd/dev/sweet_cam.c'
save(F, subs(F, load(F), [
    ('''static uint32_t sh_n;
''', '''static uint32_t sh_n;
static bool sh_freed;                           /* (mk_vfefetch.py) */
'''),
    ('''bool
lv_cam_shot_next(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *stride)
{
	OSMemoryBarrier();
	return OSCompareAndSwap(3, 2, &sh_state) && sh_wait(pa, w, h, stride);
}
''', '''/* (mk_vfefetch.py) the raw frame is not needed any more: the next one of the series may be taken */
void lv_cam_shot_free(void);
void
lv_cam_shot_free(void)
{
	OSMemoryBarrier();
	sh_freed = OSCompareAndSwap(3, 2, &sh_state);
}

bool
lv_cam_shot_next(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *stride)
{
	OSMemoryBarrier();
	const bool go = sh_freed || OSCompareAndSwap(3, 2, &sh_state);
	sh_freed = false;
	return go && sh_wait(pa, w, h, stride);
}
'''),
    ('''	OSMemoryBarrier();
	sh_state = 1;
	return sh_wait(''', '''	sh_freed = false;
	OSMemoryBarrier();
	sh_state = 1;
	return sh_wait('''),
    ('''static void
cam_wm0(uint64_t pa)
''', '''uint64_t lv_cam_shot_pa(void);          /* (mk_vfefetch.py) */
uint64_t
lv_cam_shot_pa(void)
{
	return sh_pa();
}

static void
cam_wm0(uint64_t pa)
'''),
]))
print('mk_vfefetch: ok')
