"""lavender: the camera's colours through the sensor's colour matrix (patch 1493).

The conversion of the raw frame had a white balance and a gamma only: what the sensor's own red, green and blue see overlaps,
so its picture is pale without a colour matrix (on a chart of 24 colours about 18 CIE76 units off on average; with the
matrix on the gamma-coded values 4-6). The phone's vendor partition has the maker's calibration for this camera module:
libchromatix_lavender_MODULE_default_preview*.so holds the R/G and B/G of grey under seven lights, five pairs of colour
temperatures and the matrix for each of the six ranges between them. sweet_cam.c reads it at run time, beside the sensor's
tables (no vendor data here), checks its shape, places the white balance's gains among the lights and gives the
matrix, mixed inside a pair. The NEON conversion and the scalar one take it as part of RGB -> YCbCr (no extra step).

iOS tags the photo stream ('420f') with P3 primaries and video ('420v') with BT.709's, so '420f' frames get sRGB -> P3 on
top: before, Photos showed a finished photo a third stronger in red than its preview. With high gains the matrix
fades to 70 % (it makes the colour noise stronger as well): from 8x to 32x.
Log: "LV CAM: colour matrix ...", "camera colours: ...". lv_isp_ccm=0: no matrix and no P3, as before.

usage: python mk_ispccm.py XNU_TREE
"""
import os
import shutil
import sys

T = sys.argv[1]


def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:80])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)


shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'LavenderIspNeon.h'), T + '/iokit/Kernel/arm/LavenderIspNeon.h')
edit('/bsd/dev/sweet_cam.c', [
    ('''static bool
cam_lib_load(void)
{
''', '''/*
 * lavender (mk_ispccm.py): the maker's colour matrices of the module, from its calibration library in the vendor partition;
 * 4096ths (the file has floats, the kernel does not).
 */
static struct cam_cc {
	uint32_t state;                 /* 0 not read, 1 good, 2 none */
	int32_t light[6];               /* grey's R/G over B/G in six lights, 7500 K first */
	uint32_t trig[10];              /* five pairs of temperatures, hot first; each pair low, high */
	int32_t m[6][9];
} cam_cc[2];
static const uint32_t cam_cc_k[6] = { 7500, 6500, 5000, 4000, 2850, 2300 };

static int32_t
cam_q12(const uint8_t *p)
{
	const uint32_t f = le32(p);
	const int e = (int)((f >> 23) & 255), sh = 127 + 23 - 12 - e;
	if (sh > 30) {
		return 0;
	}
	if (sh < 1) {
		return INT32_MAX;
	}
	const int32_t v = (int32_t)((((f & 0x7fffff) | 0x800000) + (1u << (sh - 1))) >> sh);
	return (f >> 31) != 0 ? -v : v;
}

static void
cam_cc_load(const char *lib)
{
	static const uint8_t at[6] = { 1, 0, 6, 3, 2, 5 };      /* the lights' places in the file: shade, D65, D50, TL84, A, H */
	struct cam_cc *cc = &cam_cc[cam_front & 1];
	char name[96];
	uint64_t size = 0;
	const char *stem = strncmp(lib, "libmmcamera_", 12) == 0 ? lib + 12 : lib, *dot = strnstr(stem, ".so", 64);
	if (cc->state != 0 || dot == NULL) {
		return;
	}
	cc->state = 2;
	snprintf(name, sizeof(name), "libchromatix_%.*s_default_preview_%s.so", (int)(dot - stem), stem, cam_front ? "bu64297" : "3a");
	uint8_t *d = ce_file(name, &size);
	bool ok = d != NULL && size > 0x5a40 && le32(d) == 0x464c457f;
	for (unsigned i = 0; ok && i < 6; i++) {
		const int32_t rg = cam_q12(d + 0x4038 + 8 * at[i]), bg = cam_q12(d + 0x403c + 8 * at[i]);
		ok = rg > 800 && rg < 8000 && bg > 800 && bg < 8000;
		cc->light[i] = ok ? (int32_t)((int64_t)rg * 4096 / bg) : 0;
		ok = ok && (i == 0 || cc->light[i] > cc->light[i - 1]);
	}
	for (unsigned i = 0; ok && i < 10; i++) {
		cc->trig[i] = le32(d + 0x58e0 + 4 * i);
		ok = cc->trig[i] >= 1500 && cc->trig[i] <= 12000 && ((i & 1) == 0 ? i == 0 || cc->trig[i] < cc->trig[i - 2] : cc->trig[i] > cc->trig[i - 1]);
	}
	for (unsigned k = 0; ok && k < 6; k++) {
		for (unsigned r = 0; ok && r < 3; r++) {
			int32_t *m = &cc->m[k][3 * r], sum = 0;
			for (unsigned c = 0; c < 3; c++) {
				m[c] = cam_q12(d + 0x590c + 0x30 * k + 12 * r + 4 * c);
				ok = ok && m[c] > -4 * 4096 && m[c] < 4 * 4096;
				sum += ok ? m[c] : 0;
			}
			ok = ok && sum > 4096 - 82 && sum < 4096 + 82 && m[r] > 3000;
			m[1] += ok ? 4096 - sum : 0;
		}
	}
	printf("LV CAM: colour matrix of %s: %s\\n", name, d == NULL ? "no such file" : ok ? "taken" : "the layout is not the one known");
	if (d != NULL) {
		kfree_data(d, (vm_size_t)size);
	}
	__asm__ volatile ("dmb ish" ::: "memory");
	cc->state = ok ? 1 : 2;
}

/* the matrix for a camera's white balance gains (1/256); kelvin: the light they mean. false: no calibration */
bool lv_cam_ccm(unsigned front, uint32_t wr, uint32_t wb, int32_t m[9], uint32_t *kelvin);
bool
lv_cam_ccm(unsigned front, uint32_t wr, uint32_t wb, int32_t m[9], uint32_t *kelvin)
{
	const struct cam_cc *cc = &cam_cc[front & 1];
	if (cc->state != 1 || wr == 0) {
		return false;
	}
	const int32_t l = (int32_t)((uint64_t)wb * 4096 / wr);          /* (R/G) / (B/G) of what is grey now */
	uint32_t i = 0, t = cam_cc_k[0];
	while (i < 5 && l > cc->light[i + 1]) {
		i++;
	}
	if (i == 5) {
		t = cam_cc_k[5];
	} else if (l > cc->light[0]) {
		t = cam_cc_k[i] - (uint32_t)((int64_t)(cam_cc_k[i] - cam_cc_k[i + 1]) * (l - cc->light[i]) / (cc->light[i + 1] - cc->light[i]));
	}
	*kelvin = t;
	uint32_t k = 0;
	while (k < 5 && t <= cc->trig[2 * k]) {
		k++;
	}
	/* range k; above its lower pair's start it mixes with the hotter one */
	int32_t mix = 0;                        /* 1/256 of the cooler matrix */
	if (k < 5 && t < cc->trig[2 * k + 1]) {
		mix = (int32_t)((cc->trig[2 * k + 1] - t) * 256 / (cc->trig[2 * k + 1] - cc->trig[2 * k]));
	}
	for (unsigned c = 0; c < 9; c++) {
		m[c] = cc->m[k][c] + (mix != 0 ? (cc->m[k + 1][c] - cc->m[k][c]) * mix / 256 : 0);
	}
	return true;
}

static bool
cam_lib_load(void)
{
'''),
    ('''			printf("LV CAM: %s from the vendor partition, %llu bytes\\n", names[i], cam_lib_size);
''', '''			printf("LV CAM: %s from the vendor partition, %llu bytes\\n", names[i], cam_lib_size);
			cam_cc_load(names[i]);          /* (mk_ispccm.py) */
'''),
])
edit('/iokit/Kernel/arm/LavenderNeon.cpp', [
    ('''bool lv_ispn_begin(const uint8_t *raw, const uint32_t *geo, const uint32_t *gain, const uint32_t *af, uint32_t awr,
    uint32_t awb, bool front, bool full, bool m709);
void lv_ispn_band''', '''bool lv_ispn_begin(const uint8_t *raw, const uint32_t *geo, const uint32_t *gain, const uint32_t *af, uint32_t awr,
    uint32_t awb, bool front, bool full, const int16_t *col);
void lv_ispn_colour(const int32_t *m, bool full, bool m709, int16_t *col);
void
lv_ispn_colour(const int32_t *m, bool full, bool m709, int16_t *col)            /* lavender (mk_ispccm.py) */
{
	ispn_colour(m, full, m709, col);
}
void lv_ispn_band'''),
    ('''    uint32_t awb, bool front, bool full, bool m709)
{
''', '''    uint32_t awb, bool front, bool full, const int16_t *col)
{
'''),
    ('''	j->m709 = m709;
''', '''	memcpy(j->col, col, sizeof(j->col));    /* (mk_ispccm.py) */
'''),
])
edit('/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''extern "C" bool lv_ispn_begin(const uint8_t *raw, const uint32_t *geo, const uint32_t *gain, const uint32_t *af, uint32_t awr,
    uint32_t awb, bool front, bool full, bool m709);
''', '''extern "C" bool lv_ispn_begin(const uint8_t *raw, const uint32_t *geo, const uint32_t *gain, const uint32_t *af, uint32_t awr,
    uint32_t awb, bool front, bool full, const int16_t *col);
extern "C" void lv_ispn_colour(const int32_t *m, bool full, bool m709, int16_t *col);   /* lavender (mk_ispccm.py) */
extern "C" bool lv_cam_ccm(unsigned front, uint32_t wr, uint32_t wb, int32_t m[9], uint32_t *kelvin);   /* bsd/dev/sweet_cam.c */
static uint32_t s_isp_ccm = 1;          /* lv_isp_ccm=0: no colour matrix */
static int16_t s_isp_col[7];            /* ispn_colour: luma's weights (128ths), chroma's (4096ths) */

/* this frame's colours: the sensor's matrix for the white balance in force, P3 for the photo stream ('420f') */
static void
isp_colours(bool front, bool full)
{
	static const int32_t p3[9] = { 3369, 727, 0, 136, 3960, 0, 70, 296, 3730 };     /* linear sRGB -> P3 (D65) */
	int32_t m[9] = { 4096, 0, 0, 0, 4096, 0, 0, 0, 4096 };
	uint32_t kelvin = 0, lines = 0, gain = 0x20, vts = 0, keep = 256;
	const bool cc = s_isp_ccm != 0 && lv_cam_ccm(front, s_cam_wb_r, s_cam_wb_b, m, &kelvin);
	if (cc) {
		lv_cam_live_exp(&lines, &gain, &vts);           /* gain 0x20: 1x */
		const uint32_t g = (uint32_t)((uint64_t)gain * s_cam_dg / 0x20 / 256);
		keep = g <= 8 ? 256 : g >= 32 ? 179 : 256 - (g - 8) * 77 / 24;
		for (unsigned i = 0; i < 9; i++) {
			const int32_t one = i % 4 == 0 ? 4096 : 0;
			m[i] = one + (m[i] - one) * (int32_t)keep / 256;
		}
		if (full) {
			int32_t t[9];
			for (unsigned r = 0; r < 3; r++) {
				for (unsigned c = 0; c < 3; c++) {
					t[3 * r + c] = (p3[3 * r] * m[c] + p3[3 * r + 1] * m[3 + c] + p3[3 * r + 2] * m[6 + c] + 2048) >> 12;
				}
			}
			memcpy(m, t, sizeof(m));
		}
		for (unsigned r = 0; r < 3; r++) {
			m[3 * r + 1] = 4096 - m[3 * r] - m[3 * r + 2];          /* grey stays grey */
		}
	}
	lv_ispn_colour(m, full, !full && s_isp_709 != 0, s_isp_col);
	static uint32_t said, lastk;
	if (cc && said < 40 && (kelvin > lastk + 400 || kelvin + 400 < lastk)) {
		said++;
		lastk = kelvin;
		LOG("camera colours: %s camera, light %u K, matrix at %u/256 (gain %u/32 x %u/256), %s: luma %d %d %d /128, Cb %d %d, Cr %d %d",
		    front ? "front" : "back", kelvin, keep, gain, s_cam_dg, full ? "P3" : "sRGB", s_isp_col[0], s_isp_col[1], s_isp_col[2],
		    s_isp_col[3], s_isp_col[4], s_isp_col[5], s_isp_col[6]);
	}
}
'''),
    ('''	/* lavender (mk_isp709.py): video range ('420v') in BT.709 as iOS tags it, full range ('420f') in BT.601 */
	const bool m709 = !full && s_isp_709 != 0;
	const int kyr = m709 ? 54 : 77, kyg = m709 ? 183 : 150, kyb = m709 ? 19 : 29;
	const int kbr = m709 ? -29 : -43, kbg = m709 ? -99 : -85, krg = m709 ? -116 : -107, krb = m709 ? -12 : -21;
''', '''	/* lavender (mk_isp709.py, mk_ispccm.py): video range ('420v') in BT.709 as iOS tags it, full range in BT.601 */
	const int16_t *col = s_isp_col;
	const int yoff = full ? 0 : 16;
'''),
    ('''				yo[x] = (uint8_t)(full ? Y : 16 + ((Y * 219) >> 8));
				if (!(x & 1)) {
					co[x] = (uint8_t)cb;
					co[x + 1] = (uint8_t)cr;
				}
				continue;
''', '''				yo[x] = (uint8_t)(yoff + Y > 255 ? 255 : yoff + Y);
				if (!(x & 1)) {
					co[x] = (uint8_t)cb;
					co[x + 1] = (uint8_t)cr;
				}
				continue;
'''),
    ('''			Y = (kyr * R + kyg * G + kyb * B) >> 8;
			ysum += (uint32_t)Y;
			yo[x] = (uint8_t)(full ? Y : 16 + ((Y * 219) >> 8));
			/* (mk_ispreuse.py) chroma for every computed row (a copied even row needs it), once per cell */
			cb = 128 + ((kbr * R + kbg * G + 128 * B) >> 8);
			cr = 128 + ((128 * R + krg * G + krb * B) >> 8);
			if (!full) {
				cb = 128 + (((cb - 128) * 224) >> 8);
				cr = 128 + (((cr - 128) * 224) >> 8);
			}
''', '''			Y = (col[0] * R + col[1] * G + col[2] * B) >> 7;
			Y = Y < 0 ? 0 : Y > 255 ? 255 : Y;
			ysum += (uint32_t)Y;
			yo[x] = (uint8_t)(yoff + Y > 255 ? 255 : yoff + Y);
			/* (mk_ispreuse.py) chroma for every computed row (a copied even row needs it), once per cell */
			cb = 128 + ((col[3] * (R - G) + col[4] * (B - G) + 2048) >> 12);
			cr = 128 + ((col[5] * (R - G) + col[6] * (B - G) + 2048) >> 12);
'''),
    ('''	s_band_out[k].ysum = ysum;
''', '''	s_band_out[k].ysum = full ? ysum : ysum * 256 / 220;    /* (mk_ispccm.py: luma's weights are video range's) */
'''),
    ('''	PE_parse_boot_argn("lv_isp_709", &s_isp_709, sizeof(s_isp_709));        /* (mk_isp709.py) */
''', '''	PE_parse_boot_argn("lv_isp_709", &s_isp_709, sizeof(s_isp_709));        /* (mk_isp709.py) */
	PE_parse_boot_argn("lv_isp_ccm", &s_isp_ccm, sizeof(s_isp_ccm));        /* (mk_ispccm.py) */
'''),
    ('''		s_job.neon = s_cam_neon != 0 && lv_ispn_begin(raw, geo, g3, af, s_cam_wb_r, s_cam_wb_b, front != 0, full,
		    !full && s_isp_709 != 0);
''', '''		isp_colours(front != 0, full);          /* (mk_ispccm.py) */
		s_job.neon = s_cam_neon != 0 && lv_ispn_begin(raw, geo, g3, af, s_cam_wb_r, s_cam_wb_b, front != 0, full, s_isp_col);
'''),
])
print('mk_ispccm: ok')
