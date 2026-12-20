"""lavender: the second rear camera (S5K5E8, 5 megapixels) beside the main one (patch 1549).

For Portrait: iOS makes its depth from a pair of cameras. The sensor sits on CCI bus 0 (7-bit address 0x18), CSIPHY0, two lanes.
Everything runs in the main camera's live thread (the CCI block's status register is common to both buses):

  sensor --CSIPHY0--> CSID0 --ISPIF RDI1--> VFE0 RDI1 --write master 1--> two buffers in turn (RAW10, 1296x972, 30 frames/s)

The register tables come from the maker's library in the vendor partition, read at run time like the main camera's.
The main camera's power-up already feeds this one (AVDD, DVDD, VIO, reset, mclk0); mclk0 goes from the crystal to 24 MHz here.

lv:cam2 1 | 0 starts / stops it while the main camera streams, lv:cam2 e EXP GAIN sets a fixed exposure (e 0: its own again), lv:cam2 sends the newest frame.
lv_cam2_frame() gives the newest frame to the ISP emulation. Nothing starts it by itself yet.

usage: python mk_cam2.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(a, b, n=1):
    global s
    assert s.count(a) == n, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''static void
cam_live_run(void)
{
''', r'''/* ---------------- the second rear camera (mk_cam2.py) */
#define C2_ADDR         0x18
#define C2_RES          1u              /* 1296x972, the sensor bins two by two */
#define C2_BUF          (2u << 20)
#define C2_WM           1u              /* write master 1 (0: RDI0; 2, 3: the pixel path) */
#define C2_WMR(r)       (0x0a0u + 0x2cu * C2_WM + (r))

static struct {
	volatile uint32_t want, on, exp, gain, set, seq;
	uint32_t w, h, stride, failed, last, n_frames, ae, ae_at, vts;
	vm_offset_t phy, buf[2];
	uint64_t pa[2], t0;
	uint8_t *lib;
	uint64_t lib_size;
	struct cam_table init, mode, start, stop;
} c2 = { .exp = 900, .gain = 0x40, .ae = 1 };

static const struct {
	uint32_t off;
	const char *name;
} c2_branches[] = {
	{ 0x3024, "csi0phytimer" }, { 0x3740, "csiphy0" }, { 0x3730, "cphy_csid0" }, { 0x30bc, "csi0_ahb" }, { 0x30b4, "csi0" },
	{ 0x30e4, "csi0pix" }, { 0x30d4, "csi0rdi" },
};

static bool
c2_load(void)
{
	const uint8_t *d = NULL;
	uint32_t dsize = 0;

	if (c2.start.n != 0) {
		return true;
	}
	c2.lib = ce_file("libmmcamera_lavender_s5k5e8_ofilm_i.so", &c2.lib_size);
	if (c2.lib == NULL || c2.lib_size < 0x34 || le32(c2.lib) != 0x464c457f || c2.lib[4] != 1) {
		printf("LV CAM2: no library of the second camera\n");
		return false;
	}
	uint32_t shoff = le32(c2.lib + 0x20), shent = le16(c2.lib + 0x2e), shnum = le16(c2.lib + 0x30), shstr = le16(c2.lib + 0x32);
	if (shent < 40 || shstr >= shnum || (uint64_t)shoff + (uint64_t)shent * shnum > c2.lib_size) {
		return false;
	}
	uint32_t stroff = le32(c2.lib + shoff + shent * shstr + 0x10);
	for (uint32_t i = 0; i < shnum && d == NULL; i++) {
		const uint8_t *sh = c2.lib + shoff + shent * i;
		uint32_t nm = stroff + le32(sh), off = le32(sh + 0x10), sz = le32(sh + 0x14);
		if ((uint64_t)nm + 6 <= c2.lib_size && memcmp(c2.lib + nm, ".data", 6) == 0 && (uint64_t)off + sz <= c2.lib_size) {
			d = c2.lib + off;
			dsize = sz;
		}
	}
	if (d == NULL || dsize < 0xb0000 || strncmp((const char *)d + 8, "lavender_s5k5e8", 15) != 0 ||
	    !cam_table_at(d, dsize, 0x9f70, 3000, &c2.init) || !cam_table_at(d, dsize, 0x5c0d4 + 24016 * C2_RES, 3000, &c2.mode) ||
	    !cam_table_at(d, dsize, 0x65dc, 100, &c2.stop) || !cam_table_at(d, dsize, 0x62ac, 100, &c2.start) ||
	    c2.init.n < 20 || c2.mode.n < 20 || c2.stop.n == 0) {
		printf("LV CAM2: the library's layout is not the one known\n");
		c2.start.n = 0;
		return false;
	}
	const uint8_t *o = d + 0xae238 + 0x60 * C2_RES;
	c2.w = le16(o);
	c2.h = le16(o + 2);
	c2.stride = (c2.w * 10 / 8 + 7) & ~7u;
	c2.vts = le16(o + 6);
	return c2.w != 0 && c2.stride * c2.h <= C2_BUF;
}

static int
c2_table(const struct cam_table *t)
{
	int bad = 0;

	for (unsigned i = 0; i < t->n; i++) {
		const uint8_t *e = t->e + 8 * i;
		uint16_t reg = le16(e), val = le16(e + 2);
		uint32_t dl = le32(e + 4);
		uint8_t b[4] = { (uint8_t)(reg >> 8), (uint8_t)reg, (uint8_t)(val >> 8), (uint8_t)val };
		int r = t->data_type == 2 ? cci_write(0, C2_ADDR, b, 4) : (b[2] = (uint8_t)val, cci_write(0, C2_ADDR, b, 3));
		bad += r != 0;
		if (dl > 100) {
			delay(dl);
		} else if (dl != 0) {
			IOSleep(dl);
		}
	}
	return bad;
}

static int
c2_reg16(uint16_t reg, uint32_t v)
{
	const uint8_t b[4] = { (uint8_t)(reg >> 8), (uint8_t)reg, (uint8_t)(v >> 8), (uint8_t)v };
	return cci_write(0, C2_ADDR, b, 4);
}

/* the sensor's own exposure: green's mean of a sparse grid to a sixth of the range; lines first, then analog gain (0x20 = 1x) */
static void
c2_expose(void)
{
	const uint8_t *raw = (const uint8_t *)c2.buf[c2.last ^ C2_DONE_XOR];
	uint32_t sum = 0, n = 0;

	for (uint32_t y = 16; y + 16 < c2.h; y += 32) {
		for (uint32_t x = 16; x + 16 < c2.w; x += 32) {
			const uint8_t *p = raw + y * c2.stride + x / 4 * 5;     /* first and second pixel of a row: one is green */
			const uint32_t r0 = p[0], r1 = p[1], q0 = p[c2.stride], q1 = p[c2.stride + 1];
			sum += r0 + q1 < r1 + q0 ? r1 + q0 : r0 + q1;   /* the brighter diagonal is green's */
			n += 2;
		}
	}
	const uint32_t m16 = n != 0 ? sum * 16 / n : 0, black = 16 * 16, want = 42 * 16;
	const uint32_t lin = m16 > black + 8 ? m16 - black : 8;
	uint64_t eg = (uint64_t)c2.exp * c2.gain * want / lin;
	const uint64_t now = (uint64_t)c2.exp * c2.gain;
	if (eg * 100 > now * 92 && eg * 100 < now * 108) {
		return;
	}
	eg = (eg + now) / 2;
	const uint32_t top = c2.vts > 100 ? c2.vts - 16 : 1000;
	uint32_t e = (uint32_t)(eg / 0x20), g = 0x20;
	if (e > top) {
		e = top;
		g = (uint32_t)(eg / top);
	}
	c2.exp = e < 4 ? 4 : e;
	c2.gain = g > 0x200 ? 0x200 : g < 0x20 ? 0x20 : g;
	c2.set = 1;
}

static void
c2_path_off(void)
{
	wr(cr_ispif, 0x248, 0xfcffffffu);               /* RDI1 off at the frame boundary */
	for (int i = 0; i < 50 && (rd(cr_ispif, 0x2d4) & 0xf) != 0xf; i++) {
		IOSleep(2);
	}
	wr(cr_vfe, 0xcec, 1u << (2 * C2_WM));
	wr(cr_vfe, 0x470, 0);
	wr(cr_vfe, 0x4ac, 4);
	wr(cr_ispif, 0x268, 0);
	if (c2.phy != 0) {
		wr(c2.phy, 0x814, 0);
		wr(c2.phy, 0x818, 0);
	}
	wr(cr_csid, 0x010, 0x7fff);
	delay(50);
	for (unsigned i = sizeof(c2_branches) / sizeof(c2_branches[0]); i-- > 0;) {
		(void)cam_branch(c2_branches[i].off, false, c2_branches[i].name);
	}
}

static bool
c2_path_on(void)
{
	bool ok = true;

	if (c2.phy == 0) {
		c2.phy = ml_io_map(CSIPHY1_PA - 0x1000u, 0x1000);
	}
	for (unsigned i = 0; i < 2; i++) {
		if (c2.buf[i] == 0) {
			void *va = NULL;
			uint64_t pa = topaz_gpu_pool_alloc(C2_BUF, &va);
			if (pa == 0 || va == NULL || pa + C2_BUF > 0xC0000000ull) {
				printf("LV CAM2: no pool memory (0x%llx)\n", pa);
				return false;
			}
			c2.buf[i] = (vm_offset_t)va;
			c2.pa[i] = pa;
		}
	}
	/* mclk0: 24 MHz from MMPLL10, which the main camera runs */
	if ((rd(cam_mmcc, 0x190) & 0x80000007u) == 0x80000007u) {
		wr(cam_mmcc, 0x3360 + 0x08, 0x01);
		wr(cam_mmcc, 0x3360 + 0x0c, 0xe8);
		wr(cam_mmcc, 0x3360 + 0x10, 0xe7);
		ok = cam_rcg(0x3360, 0x2301, "mclk0");
	}
	ok = ok && cam_rcg(0x3090, 0x505, "csi0") && cam_rcg(0x3000, 0x505, "csi0phytimer");
	for (unsigned i = 0; ok && i < sizeof(c2_branches) / sizeof(c2_branches[0]); i++) {
		ok = cam_branch(c2_branches[i].off, true, c2_branches[i].name);
	}
	if (!ok) {
		return false;
	}
	wr(cr_csid, 0x068, 1u << 11);
	wr(cr_csid, 0x010, 0x7fff);
	bool cr = cam_irq_wait(cr_csid, 0x06c, 1u << 11, 50);
	wr(cr_csid, 0x064, rd(cr_csid, 0x06c));
	wr(c2.phy, 0x800, 1);
	IOSleep(6);
	wr(c2.phy, 0x800, 0);
	if (!cr) {
		printf("LV CAM2: CSID0 does not reset\n");
		return false;
	}
	/* VFE0: RDI1 -> write master 1 */
	wr(cr_vfe, C2_WMR(0x14), 31u << 2);
	wr(cr_vfe, C2_WMR(0x24), 0xffffffffu);                  /* every frame */
	wr(cr_vfe, C2_WMR(0x04), (uint32_t)c2.pa[0]);
	wr(cr_vfe, C2_WMR(0x0c), (uint32_t)c2.pa[1]);
	wr(cr_vfe, 0x470, 4u | (3u << 28));
	wr(cr_vfe, 0x090, (rd(cr_vfe, 0x090) & 0x0000ffffu) | (0xdu << 24));
	wr(cr_vfe, C2_WMR(0x28), 0xffffffffu);
	wr(cr_vfe, C2_WMR(0x18), 0x058000ffu);                  /* the line buffer: past the pixel path's part */
	wr(cr_vfe, C2_WMR(0x14), (31u << 2) | 2);               /* frame based */
	wr(cr_vfe, 0xcec, 2u << (2 * C2_WM));
	wr(cr_vfe, 0x080, 1u << C2_WM);
	wr(cr_vfe, 0x4ac, 4);
	/* ISPIF: CSID0 -> VFE0 RDI1 */
	wr(cr_mux, 0x028, rd(cr_mux, 0x028) & ~0xf0u);
	wr(cr_ispif, 0x244, rd(cr_ispif, 0x244) & ~0x3000u);
	wr(cr_ispif, 0x268, 1);
	wr(cr_ispif, 0x248, 0xfdffffffu);
	/* CSID0: two lanes from PHY 0, RAW10 on VC 0 */
	wr(cr_csid, 0x004, 0x00000101);
	wr(cr_csid, 0x008, 9);
	wr(cr_csid, 0x014, (rd(cr_csid, 0x014) & ~0xffu) | 0x2b);
	wr(cr_csid, 0x024, 0x23);
	wr(cr_csid, 0x068, 0xffffffffu);
	/* CSIPHY0 */
	static const uint32_t lanes[3] = { 0x000, 0x200, 0x700 };
	wr(c2.phy, 0x814, 0x85);
	wr(c2.phy, 0x818, 0x01);
	wr(c2.phy, 0x81c, 0x02);
	for (unsigned i = 0; i < 3; i++) {
		uint32_t l = lanes[i];
		wr(c2.phy, l + 0x00, 0xd7);
		wr(c2.phy, l + 0x04, 0x08);
		wr(c2.phy, l + 0x08, 0x14);
		wr(c2.phy, l + 0x10, 0x52);
		wr(c2.phy, l + 0x2c, 0x01);
		wr(c2.phy, l + 0x30, 0x02);
		wr(c2.phy, l + 0x34, 0x03);
		wr(c2.phy, l + 0x38, 0x01);
		wr(c2.phy, l + 0x1c, 0x0a);
		wr(c2.phy, l + 0x3c, 0xb8);
	}
	wr(c2.phy, 0x700, 0xc0);
	wr(c2.phy, 0x70c, 0xa5);
	wr(c2.phy, 0x728, 0x04);
	for (uint32_t o = 0x82c; o <= 0x854; o += 4) {
		wr(c2.phy, o, 0);
	}
	return true;
}

static void
c2_stop(void)
{
	if (!c2.on) {
		return;
	}
	c2.on = 0;
	c2_path_off();                          /* first: RDI1 stops at the end of a frame, so frames must still come */
	(void)c2_table(&c2.stop);
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - c2.t0, &ns);
	printf("LV CAM2: stopped: %u frames in %llu ms\n", c2.n_frames, ns / 1000000);
}

static void
c2_start(void)
{
	uint32_t id = 0;

	if (!c2_load() || cam_reg(0, C2_ADDR, 0x0000, 2, 2, &id) != 0 || id != 0x5e80) {
		printf("LV CAM2: the sensor does not answer (id 0x%04x)\n", id);
		c2.failed = 1;
		return;
	}
	if (!c2_path_on()) {
		c2_path_off();
		c2.failed = 1;
		return;
	}
	int bad = c2_table(&c2.init) + c2_table(&c2.mode);
	bad += c2_reg16(0x0202, c2.exp) + c2_reg16(0x0204, c2.gain);
	c2.set = 0;
	bad += c2_table(&c2.start);
	c2.last = rd(cr_vfe, 0x338) >> C2_WM & 1;
	c2.seq = c2.n_frames = 0;
	c2.t0 = mach_absolute_time();
	c2.on = 1;
	printf("LV CAM2: streaming %ux%u (%d table errors)\n", c2.w, c2.h, bad);
}

/* in the live thread, every 2 ms */
static void
c2_service(void)
{
	if (cam_front || !c2.want) {
		c2_stop();
		c2.failed = 0;
		return;
	}
	if (!c2.on) {
		if (!c2.failed) {
			c2_start();
		}
		return;
	}
	const uint32_t now = rd(cr_vfe, 0x338) >> C2_WM & 1;
	if (now != c2.last) {                   /* the other buffer is written now: this one is whole */
		c2.last = now;
		c2.n_frames++;
		OSMemoryBarrier();
		c2.seq++;
	}
	if (c2.ae && c2.n_frames != c2.ae_at && c2.n_frames % 6 == 0) {        /* (the last setting is in the picture since three) */
		c2.ae_at = c2.n_frames;
		c2_expose();
	}
	if (c2.set) {
		c2.set = 0;
		(void)c2_reg16(0x0202, c2.exp);
		(void)c2_reg16(0x0204, c2.gain);
	}
}

/* the newest whole frame; it stays whole for ~30 ms */
uint32_t lv_cam2_frame(uint64_t *pa, const uint8_t **raw, uint32_t *w, uint32_t *h, uint32_t *stride);
uint32_t
lv_cam2_frame(uint64_t *pa, const uint8_t **raw, uint32_t *w, uint32_t *h, uint32_t *stride)
{
	if (!c2.on || c2.seq < 2) {
		return 0;
	}
	const uint32_t i = c2.last ^ C2_DONE_XOR;
	*pa = c2.pa[i];
	*raw = (const uint8_t *)c2.buf[i];
	*w = c2.w;
	*h = c2.h;
	*stride = c2.stride;
	return c2.seq;
}

void lv_cam2_cmd(const char *a);
void
lv_cam2_cmd(const char *a)
{
	while (*a == ' ') {
		a++;
	}
	if (*a == '0' || *a == '1') {
		c2.want = *a == '1';
	} else if (*a == 'e') {
		uint32_t v[2] = { 0, 0 }, k = 0;
		for (a++; *a != 0 && k < 2;) {
			while (*a == ' ') {
				a++;
			}
			while (*a >= '0' && *a <= '9') {
				v[k] = v[k] * 10 + (uint32_t)(*a++ - '0');
			}
			k++;
		}
		c2.ae = v[0] == 0;                      /* "e 0": by itself again */
		c2.exp = v[0] != 0 ? v[0] : c2.exp;
		c2.gain = v[0] != 0 ? v[1] : c2.gain;
		c2.set = 1;
	} else {
		uint64_t pa;
		const uint8_t *raw;
		uint32_t w, h, st, n = lv_cam2_frame(&pa, &raw, &w, &h, &st);
		printf("LV CAM2: exposure %u lines, gain 0x%x\n", c2.exp, c2.gain);
		printf("LV CAM2: frame %u; CSID0 0x%08x ISPIF rdi1 0x%08x 0x%08x\n", n, c2.on ? rd(cr_csid, 0x06c) : 0,
		    c2.on ? rd(cr_ispif, 0x2d4) : 0, c2.on ? rd(cr_ispif, 0x220) : 0);
		if (n != 0) {
			lv_usb_shot_raw(pa, w, h, st);
		}
	}
}

static void
cam_live_run(void)
{
''')
# the ISPIF resets its RDI1 in the clocks of CSID0, the input RDI1 was last given: without them the reset never ends and the
# main camera gives no frames after a run of both
sub('''	wr(cr_ispif, 0x208, rd(cr_ispif, 0x208) | (1u << 27));
''', '''	static const uint32_t csi0[] = { 0x30bc, 0x30b4, 0x30e4, 0x30d4 };      /* lavender (mk_cam2.py): ahb, core, pix, rdi */
	(void)cam_rcg(0x3090, 0x505, "csi0");
	for (unsigned i = 0; i < 4; i++) {
		(void)cam_branch(csi0[i], true, "csi0 for the reset");
	}
	wr(cr_ispif, 0x208, rd(cr_ispif, 0x208) | (1u << 27));
''')
sub('''	bool ir = cam_irq_wait(cr_ispif, 0x21c, 1u << 27, 50);
''', '''	bool ir = cam_irq_wait(cr_ispif, 0x21c, 1u << 27, 50);
	for (unsigned i = 4; i-- > 0;) {
		(void)cam_branch(csi0[i], false, "csi0 for the reset");
	}
''')
# PING_PONG_STATUS gives the buffer being written; the finished one is the other
s = s.replace('#define C2_WMR(r)', '#define C2_DONE_XOR     1u              /* 0x338: the buffer written now, 1 = the second */\n#define C2_WMR(r)')
sub('''		vf_irq(s0);                     /* lavender (mk_vfepix.py) */
''', '''		vf_irq(s0);                     /* lavender (mk_vfepix.py) */
		c2_service();                   /* lavender (mk_cam2.py) */
''')
sub('''	vf_stop();                              /* lavender (mk_vfepix.py) */
	vf_want_w = 0; ''', '''	c2_stop();                              /* lavender (mk_cam2.py) */
	vf_stop();                              /* lavender (mk_vfepix.py) */
	vf_want_w = 0; ''')
open(p, 'w', newline='\n').write(s)

p = sys.argv[1] + '/bsd/dev/sweet_usb.c'
s = open(p, newline='').read()
i = s.index('		extern void lv_cam_raw(const char *arg);')
i = s.rindex('\n', 0, s.rindex('if (', 0, i)) + 1
line = s[i:s.index('\n', i)]
assert 'lv:camraw' in line, line
ind = line[:len(line) - len(line.lstrip())]
body = line.strip()
if body.startswith('}'):                        # "} else if (... camraw ...) {"
    s = s[:i] + ind + '''} else if (strncmp(cmd, "lv:cam2", 7) == 0) {
		extern void lv_cam2_cmd(const char *a);        /* lavender (mk_cam2.py): bsd/dev/sweet_cam.c */
		lv_cam2_cmd(cmd + 7);
''' + s[i:]
else:
    raise SystemExit('camraw line: ' + line)
open(p, 'w', newline='\n').write(s)
print('mk_cam2: ok')
