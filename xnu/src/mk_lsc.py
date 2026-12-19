"""lavender: lens shading correction, from the factory calibration in the camera module's own memory.

The corners get 2.4 to 3.5 times less light than the centre, and differently per colour. Both modules carry a mesh of
17 x 13 light levels of an even grey for R, Gr, Gb and B (big endian, 10 bits, with a checksum) in an EEPROM on the sensor's bus: read
once a boot, at the camera's first start. The previews' hardware path gets it through VFE0's rolloff module, the photos'
NEON path multiplies the raw samples by it.

lv_lsc: per cent of the correction, default 100; 0: none.

usage: python mk_lsc.py XNU_TREE (after mk_ispstamp.py)
"""
import sys

root = sys.argv[1]


def edit(path, subs):
    p = root + '/' + path
    s = open(p, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (path, s.count(old), old[:90])
        s = s.replace(old, new)
    open(p, 'w', newline='\n').write(s)


LOAD = r'''/*
 * lavender (mk_lsc.py): the lens shading mesh the factory measured for this very module: what R, Gr, Gb, B
 * saw of an even grey at 17 x 13 places, corner to corner over the sensor; kept as the gains that make it even (1024 = 1.0). 0x82 says it is there, 0x83.. are covered by the checksum at 0x76f.
 */
#define LSC_N           221u
#define LSC_AT          0x82u
#define LSC_LEN         (0x770u - LSC_AT)
static uint16_t cam_lsc[2][4][LSC_N];
static uint32_t cam_lsc_state[2];       /* 0 not read, 1 good, 2 none */

const uint16_t *lv_cam_lsc(unsigned front);
const uint16_t *
lv_cam_lsc(unsigned front)
{
	return cam_lsc_state[front & 1] == 1 ? &cam_lsc[front & 1][0][0] : NULL;
}

static void
cam_lsc_load(void)
{
	static uint8_t b[LSC_LEN];
	const unsigned f = cam_front & 1, addr = f ? 0x50 : 0x51;
	uint32_t pct = 100, sum = 0, lo = 0xffff, hi = 0, bad = 0, top[4] = { 1, 1, 1, 1 };
	uint64_t t0 = mach_absolute_time(), ns = 0;

	if (cam_lsc_state[f] != 0) {
		return;
	}
	cam_lsc_state[f] = 2;
	(void)PE_parse_boot_argn("lv_lsc", &pct, sizeof(pct));
	if (pct == 0) {
		return;
	}
	/* 400 kHz for this memory */
	wr(cam_cci, CCI_M(1, 0x00), 0x0014001c);
	wr(cam_cci, CCI_M(1, 0x04), 0x00150015);
	wr(cam_cci, CCI_M(1, 0x08), 0x000d0012);
	wr(cam_cci, CCI_M(1, 0x0c), 0x20);
	for (uint32_t i = 0; i < LSC_LEN && bad == 0; i += 12) {
		const uint32_t at = LSC_AT + i, n = LSC_LEN - i < 12 ? LSC_LEN - i : 12;
		const uint8_t a[2] = { (uint8_t)(at >> 8), (uint8_t)at };
		bad = cci_write(1, addr, a, 2) != 0 || cci_read(1, addr, b + i, n) != 0;
	}
	cci_timing();
	for (uint32_t i = 1; i < LSC_LEN - 1; i++) {
		sum += b[i];
	}
	for (uint32_t i = 0; i < 4 * LSC_N; i++) {
		const uint32_t v = (uint32_t)b[5 + 2 * i] << 8 | b[6 + 2 * i];
		lo = v < lo ? v : lo;
		hi = v > hi ? v : hi;
		top[i & 3] = v > top[i & 3] ? v : top[i & 3];
	}
	for (uint32_t i = 0; i < 4 * LSC_N; i++) {
		const uint32_t v = (uint32_t)b[5 + 2 * i] << 8 | b[6 + 2 * i];
		const uint32_t g = 1024 + (top[i & 3] * 1024 / (v == 0 ? 1 : v) - 1024) * pct / 100;
		cam_lsc[f][i & 3][i / 4] = (uint16_t)(g > 8191 ? 8191 : g);
	}
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	const bool ok = bad == 0 && b[0] == 1 && sum % 255 + 1 == b[LSC_LEN - 1] && lo >= 64 && hi < 1024;
	printf("LV CAM: lens shading of the %s module: %s (read %s, flag %u, sum %u of %u, levels %u..%u, %u %%, %llu ms)\n", f ? "front" : "main",
	    ok ? "taken" : "not usable", bad ? "failed" : "ok", b[0], sum % 255 + 1, b[LSC_LEN - 1], lo, hi, pct, ns / 1000000);
	for (uint32_t c = 0; ok && c < 4; c++) {                /* gains, 1/1024 */
		const uint16_t *m = cam_lsc[f][c];
		printf("LV CAM: lens shading %s: corners %u %u %u %u, sides %u %u %u %u, centre %u\n", c == 0 ? "R" : c == 1 ? "Gr" : c == 2 ? "Gb" : "B",
		    m[0], m[16], m[204], m[220], m[8], m[102], m[118], m[212], m[110]);
	}
	OSMemoryBarrier();
	cam_lsc_state[f] = ok ? 1 : 2;
}

static void
cam_live_run(void)
{
'''

HW = r'''/*
 * lavender (mk_lsc.py): the rolloff module (LENS bit 8). Its grid has 16 x 12 cells of 64 x 64 samples of a colour (66 x 66
 * for the front sensor), centred on the 4:3 picture, so node (i, j) is at 64 i - 12, 64 j - 9: the module's mesh is sampled
 * there, in the crop that goes through the path. false: no calibration.
 */
static int32_t
vf_lsc_at(const uint16_t *m, int32_t x, int32_t y)      /* 1/256 of a cell of the module's mesh */
{
	int32_t i = x >> 8, j = y >> 8;
	i = i < 0 ? 0 : i > 15 ? 15 : i;
	j = j < 0 ? 0 : j > 11 ? 11 : j;
	const int32_t fx = x - i * 256, fy = y - j * 256;       /* (a little outside: the cell's slope goes on) */
	const uint16_t *a = m + 17 * j + i, *b = a + 17;
	const int32_t t = a[0] * 256 + (a[1] - a[0]) * fx, u = b[0] * 256 + (b[1] - b[0]) * fx;
	const int32_t g = (int32_t)(((int64_t)t * 256 + (int64_t)(u - t) * fy) >> 16);
	return g < 512 ? 512 : g > 8191 ? 8191 : g;
}

static bool
vf_lsc(uint32_t cx, uint32_t cy)
{
	static const uint32_t rear[11] = { 0x0b3c0000, 0x003f003f, 0x4800001f, 0x0800001f, 0, 0, 0, 0x48000000, 0x0000900c, 0, 0 };
	static const uint32_t front[11] = { 0x0b3c0000, 0x00410041, 0x47c1f020, 0x07c1f020, 0, 0, 0, 0x1f07c000, 0x00004000, 0, 0 };
	static uint32_t t[2][LSC_N];
	const uint16_t *m = lv_cam_lsc(cam_front);
	const int32_t cell = cam_front ? 66 : 64, ox = cam_front ? 0 : 12, oy = cam_front ? 4 : 9;
	if (m == NULL) {
		return false;
	}
	for (int32_t j = 0; j < 13; j++) {
		for (int32_t i = 0; i < 17; i++) {
			const int32_t x = ((int32_t)cx / 2 + cell * i - ox) * 16 * 256 / (int32_t)(cr_w / 2);
			const int32_t y = ((int32_t)cy / 2 + cell * j - oy) * 12 * 256 / (int32_t)(cr_h / 2);
			const uint32_t k = (uint32_t)(17 * j + i);
			t[0][k] = (uint32_t)vf_lsc_at(m + LSC_N, x, y) << 13 | (uint32_t)vf_lsc_at(m, x, y);                    /* Gr, R */
			t[1][k] = (uint32_t)vf_lsc_at(m + 2 * LSC_N, x, y) << 13 | (uint32_t)vf_lsc_at(m + 3 * LSC_N, x, y);    /* Gb, B */
		}
	}
	for (uint32_t i = 0; i < 11; i++) {
		wr(cr_vfe, 0x6bc + 4 * i, cam_front ? front[i] : rear[i]);
	}
	wr(cr_vfe, 0x02c, 0x100);
	vf_dmi32(0x10e, LSC_N, t[0], 0, 0);
	vf_dmi32(0x10f, LSC_N, t[1], 0, 0);
	wr(cr_vfe, 0x02c, 0);
	return true;
}

static void
vf_start(void)
{
'''

edit('bsd/dev/sweet_cam.c', [
    ('static void\nvf_start(void)\n{\n', HW),
    ('\twr(cr_vfe, 0x040, 0x606);\n', '\twr(cr_vfe, 0x040, vf_lsc(cx, cy) ? 0x706 : 0x606);      /* (mk_lsc.py) lens shading */\n'),
    ('static void\ncam_live_run(void)\n{\n', LOAD),
    ('''	int bad = cam_write_table(&cam_init, "init") + cam_write_table(&cam_mode_tab, "mode");
	uint32_t exp = cam_live_want_exp''', '''	int bad = cam_write_table(&cam_init, "init") + cam_write_table(&cam_mode_tab, "mode");
	cam_lsc_load();                         /* (mk_lsc.py) */
	uint32_t exp = cam_live_want_exp'''),
])
# the loader uses nothing of the pixel path; the pixel path comes first in the file
p = root + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
a = s.index(" * lavender (mk_lsc.py): the lens shading mesh the factory") - 3
b = s.index("static void\ncam_live_run(void)\n{\n")
block = s[a:b]
s = s[:a] + s[b:]
c = s.index(" * lavender (mk_lsc.py): the rolloff module") - 3
s = s[:c] + block + s[c:]
open(p, 'w', newline='\n').write(s)

edit('iokit/Kernel/arm/LavenderIspNeon.h', [
    ('	uint32_t awr, awb;                      /* the white balance in force / 256 (the near-grey test) */\n',
     '''	uint32_t awr, awb;                      /* the white balance in force / 256 (the near-grey test) */
	const uint16_t *lsc;                    /* (mk_lsc.py) R, Gr, Gb, B: 17 x 13 gains over the raw frame, 1024 = 1.0; or NULL */
'''),
    ('''/*
 * One raw line to gamma-coded bytes, each sample''', '''/*
 * lavender (mk_lsc.py): a raw line's shading gains (8192 = 1.0, below 4) at every 16th sample, for its even and odd samples
 */
static inline void
ispn_shade(const struct ispn_job *j, uint32_t r, bool gfirst, int ix, int16_t (*d)[2])
{
	const uint16_t *gm = j->lsc + (ix == 0 ? 221 : 442), *xm = j->lsc + (ix == 0 ? 0 : 663);
	const uint16_t *m[2] = { gfirst ? gm : xm, gfirst ? xm : gm };
	const uint32_t y = r * (12 * 256) / j->rh, fy = y & 255;
	for (uint32_t c = 0; c < 2; c++) {
		const uint16_t *a = m[c] + 17 * (y >> 8), *b = a + 17;
		for (uint32_t x = 0; x <= j->rw; x += 16) {
			const uint32_t u = x * 256 / (j->rw / 16), i = u >= 16 * 256 ? 15 : u >> 8, fx = u - i * 256;
			const uint32_t p = a[i] * (256 - fx) + a[i + 1] * fx, q = b[i] * (256 - fx) + b[i + 1] * fx;
			const uint32_t g = (p * (256 - fy) + q * fy) >> 13;
			d[x / 16][c] = (int16_t)(g > 32767 ? 32767 : g);
		}
	}
}

/*
 * One raw line to gamma-coded bytes, each sample'''),
    ('ispn_code(const struct ispn_job *j, uint8_t *d, const uint8_t *s, bool gfirst, int ix, uint64_t *gsum)\n{\n',
     '''ispn_code(const struct ispn_job *j, uint8_t *d, const uint8_t *s, uint32_t r, bool gfirst, int ix, uint64_t *gsum)
{
	static const int16_t ramp[16] = { 0, 0, 4096, 4096, 8192, 8192, 12288, 12288, 16384, 16384, 20480, 20480, 24576, 24576, 28672, 28672 };
	int16_t sg[ISPN_MAXW / 16 + 2][2];
	const int16x8_t r0 = vld1q_s16(ramp), r1 = vld1q_s16(ramp + 8);
	const bool shade = j->lsc != NULL;
	if (shade) {
		ispn_shade(j, r, gfirst, ix, sg);
	}
'''),
    ('''		const int16x8_t l0 = vqshlq_s16(vqdmulhq_s16(vreinterpretq_s16_u16(vshlq_n_u16(p0, 5)), gm), gk);
		const int16x8_t l1 = vqshlq_s16(vqdmulhq_s16(vreinterpretq_s16_u16(vshlq_n_u16(p1, 5)), gm), gk);
''', '''		int16x8_t v0 = vreinterpretq_s16_u16(vshlq_n_u16(p0, 5)), v1 = vreinterpretq_s16_u16(vshlq_n_u16(p1, 5));
		if (shade) {                            /* (mk_lsc.py) a straight line between every 16 samples */
			int32_t q0, q1;
			memcpy(&q0, sg[x / 16], 4);
			memcpy(&q1, sg[x / 16 + 1], 4);
			const int16x8_t g0 = vreinterpretq_s16_s32(vdupq_n_s32(q0));
			const int16x8_t dg = vsubq_s16(vreinterpretq_s16_s32(vdupq_n_s32(q1)), g0);
			v0 = vqshlq_n_s16(vqrdmulhq_s16(v0, vaddq_s16(g0, vqrdmulhq_s16(dg, r0))), 2);
			v1 = vqshlq_n_s16(vqrdmulhq_s16(v1, vaddq_s16(g0, vqrdmulhq_s16(dg, r1))), 2);
		}
		const int16x8_t l0 = vqshlq_s16(vqdmulhq_s16(v0, gm), gk);
		const int16x8_t l1 = vqshlq_s16(vqdmulhq_s16(v1, gm), gk);
'''),
    ('(uint64_t)(uint32_t)r * j->rs, gfirst, gfirst ? 0 : 2, stat', '(uint64_t)(uint32_t)r * j->rs, (uint32_t)r, gfirst,\n		    gfirst ? 0 : 2, stat'),
])
edit('iokit/Kernel/arm/LavenderNeon.cpp', [
    ('void lv_ispn_colour(const int32_t *m, bool full, bool m709, int16_t *col);\nvoid\n',
     'void lv_ispn_colour(const int32_t *m, bool full, bool m709, int16_t *col);\nconst uint16_t *lv_cam_lsc(unsigned front);             /* lavender (mk_lsc.py) */\nvoid\n'),
    ('	ispn_prepare(j);\n	return true;', '	j->lsc = lv_cam_lsc(front);             /* (mk_lsc.py) */\n	ispn_prepare(j);\n	return true;'),
])
print("ok")
