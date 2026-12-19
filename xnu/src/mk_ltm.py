"""lavender: local tone mapping: a dark part of the picture gets more light, a bright one a little less.

One exposure for a scene with a window or a lamp in it leaves the rest black. The shading module already multiplies the
picture by a smooth mesh of 17 x 13 gains: the same mesh carries the tones. From the levels of the raw frame's parts (the
statistics have them anyway) every node gets (mean / its level) ^ 0.3, from 0.8 to 1.7, smoothed over its neighbours and over
about a second; the fine contrast inside a part stays whole. Photos on the CPU take the same mesh.

lv_ltm: per cent of it, default 100, 0: off. Less with a total gain above 4x, none from 32x: there would only be noise.

usage: python mk_ltm.py XNU_TREE (after mk_sharp.py)
"""
import math
import sys

root = sys.argv[1]


def edit(path, subs):
    p = root + '/' + path
    s = open(p, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (path, s.count(old), old[:90])
        s = s.replace(old, new)
    open(p, 'w', newline='\n').write(s)


edit('bsd/dev/sweet_cam.c', [
    ('/* a node\'s gain in force */\nstatic uint32_t\nlsc_node(uint32_t g)\n{\n	g = 1024 + (MAX(g, 1024) - 1024) * lsc_pct / 100;\n',
     '''/* lavender (mk_ltm.py): the local tones' gains over the raw frame of the camera in use, 1024 = 1.0 */
static uint16_t lsc_tone[LSC_N];
static volatile uint32_t lsc_tone_on;

void lv_cam_tone(const uint16_t *t);
void
lv_cam_tone(const uint16_t *t)
{
	bool changed = (t != NULL) != (lsc_tone_on != 0);
	for (uint32_t i = 0; t != NULL && i < LSC_N; i++) {
		changed |= t[i] > lsc_tone[i] + 8 || t[i] + 8 < lsc_tone[i];
	}
	if (changed) {
		if (t != NULL) {
			memcpy(lsc_tone, t, sizeof(lsc_tone));
		}
		lsc_tone_on = t != NULL;
		OSMemoryBarrier();
		lsc_gen++;
	}
}

/* a node's gain in force */
static uint32_t
lsc_node(uint32_t g, uint32_t tone)
{
	g = (1024 + (MAX(g, 1024) - 1024) * lsc_pct / 100) * (lsc_tone_on != 0 ? tone : 1024) / 1024;
'''),
    ('lsc_node(cam_lsc[cam][i / LSC_N][i % LSC_N])', 'lsc_node(cam_lsc[cam][i / LSC_N][i % LSC_N], lsc_tone[i % LSC_N])'),
    ('			uint32_t g[4];\n', '			uint32_t g[4];\n			const uint32_t tone = (uint32_t)vf_lsc_at(lsc_tone, x, y);\n'),
    ('lsc_node((uint32_t)vf_lsc_at(m + c * LSC_N, x, y))', 'lsc_node((uint32_t)vf_lsc_at(m + c * LSC_N, x, y), tone)'),
    ('	cam_lsc_state[f] = 2;\n	(void)PE', '	cam_lsc_state[f] = 2;\n	lsc_tone_on = 0;\n	(void)PE'),
])

# 2^(i/32) in 1/1024, 0..31
exp2 = ', '.join(str(round(1024 * 2 ** (i / 32))) for i in range(33))
edit('iokit/Kernel/arm/LavenderIsp.cpp', [
    ('extern "C" bool lv_cam_ccm(unsigned front', '''/*
 * lavender (mk_ltm.py): the levels around the mesh's nodes (green above black of the raw frame), then their gains
 */
#define TONE_N          (17 * 13)
static uint32_t s_tone_sum[TONE_N], s_tone_n[TONE_N];
static int32_t s_tone[TONE_N];          /* 1/256 octaves, x 16: where they are now */
static int32_t s_ltm = -1;
extern "C" void lv_cam_tone(const uint16_t *t);
extern "C" const uint16_t *lv_cam_lsc(unsigned front);

static int32_t
tone_log2(uint32_t v)                   /* 1/256 octaves */
{
	if (v < 2) {
		return 0;
	}
	const uint32_t e = 31 - (uint32_t)__builtin_clz(v);
	const uint32_t f = e >= 8 ? (v >> (e - 8)) & 255 : (v << (8 - e)) & 255;
	return (int32_t)(e * 256 + f + (f * (255 - f) * 88 >> 16));
}

static void
isp_tone(bool front)
{
	uint32_t lines = 0, gain = 0x20, vts = 0;
	lv_cam_live_exp(&lines, &gain, &vts);
	const uint32_t total = (uint32_t)((uint64_t)gain * s_cam_dg / 512);     /* 1/16 */
	static const uint16_t ex[33] = { ''' + exp2 + ''' };
	static uint32_t cam = 2;
	int32_t lv[TONE_N], want[TONE_N], tmp[TONE_N];
	static uint16_t out[TONE_N];            /* in force */
	const uint16_t *m = lv_cam_lsc(front);
	if (s_ltm < 0) {
		s_ltm = 100;
		PE_parse_boot_argn("lv_ltm", &s_ltm, sizeof(s_ltm));
		s_ltm = s_ltm < 0 ? 0 : s_ltm > 200 ? 200 : s_ltm;
	}
	if (s_ltm == 0 || m == NULL) {
		return;
	}
	/* 0.3 (77/256) of the distance from the mean level; from 4x to 32x of gain down to nothing */
	const int32_t oct = tone_log2(total) - 6 * 256;
	const int32_t part = 77 * s_ltm / 100 * (oct <= 0 ? 768 : oct >= 768 ? 0 : 768 - oct) / 768;
	uint64_t all = 0;
	uint32_t cells = 0;
	for (uint32_t i = 0; i < TONE_N; i++) {         /* the node's level, x 16, with the lens's gain but without the tone's */
		const uint32_t had = out[i] != 0 && cam == (front ? 1u : 0u) ? out[i] : 1024;
		lv[i] = s_tone_n[i] < 8 ? -1 : (int32_t)((uint64_t)s_tone_sum[i] * 16 / s_tone_n[i] * m[TONE_N + i] / had);
		all += lv[i] < 0 ? 0 : (uint64_t)lv[i];
		cells += lv[i] >= 0;
	}
	if (cells == 0) {
		return;
	}
	for (uint32_t k = 0, left = 1; k < 16 && left; k++) {           /* outside the crop: as the nearest node inside */
		left = 0;
		for (uint32_t i = 0; i < TONE_N; i++) {
			tmp[i] = lv[i] >= 0 ? lv[i] : i % 17 > 0 && lv[i - 1] >= 0 ? lv[i - 1] : i % 17 < 16 && lv[i + 1] >= 0 ? lv[i + 1] :
			    i >= 17 && lv[i - 17] >= 0 ? lv[i - 17] : i < TONE_N - 17 && lv[i + 17] >= 0 ? lv[i + 17] : -1;
			left += tmp[i] < 0;
		}
		memcpy(lv, tmp, sizeof(lv));
	}
	const int32_t mean = tone_log2((uint32_t)(all / cells) + 16);
	for (uint32_t i = 0; i < TONE_N; i++) {
		const int32_t g = (mean - tone_log2((uint32_t)MAX(lv[i], 0) + 16)) * part / 256;
		want[i] = g > 196 ? 196 : g < -82 ? -82 : g;            /* 1.7, 0.8 */
	}
	for (uint32_t k = 0; k < 2; k++) {              /* over the neighbours, twice */
		for (int32_t y = 0; y < 13; y++) {
			for (int32_t x = 0; x < 17; x++) {
				const int32_t l = x > 0 ? x - 1 : 0, r = x < 16 ? x + 1 : 16;
				tmp[17 * y + x] = want[17 * y + l] + 2 * want[17 * y + x] + want[17 * y + r];
			}
		}
		for (int32_t y = 0; y < 13; y++) {
			const int32_t u = y > 0 ? y - 1 : 0, d = y < 12 ? y + 1 : 12;
			for (int32_t x = 0; x < 17; x++) {
				want[17 * y + x] = (tmp[17 * u + x] + 2 * tmp[17 * y + x] + tmp[17 * d + x]) / 16;
			}
		}
	}
	const bool jump = cam != (front ? 1u : 0u);
	cam = front ? 1 : 0;
	for (uint32_t i = 0; i < TONE_N; i++) {
		s_tone[i] = jump ? want[i] * 16 : s_tone[i] + (want[i] * 16 - s_tone[i]) / 16;
		const int32_t o = s_tone[i] / 16 + 1024;        /* 1/256 octaves, four added */
		const uint32_t f = (uint32_t)o & 255;
		const uint32_t v = ex[f / 8] + (ex[f / 8 + 1] - ex[f / 8]) * (f & 7) / 8u;
		out[i] = (uint16_t)(o >= 1024 ? v << ((o >> 8) - 4) : v >> (4 - (o >> 8)));
	}
	lv_cam_tone(out);
}

extern "C" bool lv_cam_ccm(unsigned front'''),
    ('	int64_t dr0 = 0, dg0 = 0, db0 = 0;      /* (mk_awbdark.py) */\n', '''	int64_t dr0 = 0, dg0 = 0, db0 = 0;      /* (mk_awbdark.py) */
	uint32_t tone[17], tonen[17];           /* (mk_ltm.py) */
	bzero(s_tone_sum, sizeof(s_tone_sum));
	bzero(s_tone_n, sizeof(s_tone_n));
'''),
    ('		sweet_dcache_flush((vm_offset_t)r0, 2 * rs);\n', '''		sweet_dcache_flush((vm_offset_t)r0, 2 * rs);
		bzero(tone, sizeof(tone));
		bzero(tonen, sizeof(tonen));
		uint32_t tn = (rx0 * 16 + rw / 2) / rw, tx = ((2 * tn + 1) * rw) / 32;  /* the node, where the next one's part starts */
'''),
    ('			dr0 += R - 64;\n', '''			dr0 += R - 64;
			if (rx >= tx && tn < 16) {      /* (mk_ltm.py) */
				tn++;
				tx = ((2 * tn + 1) * rw) / 32;
			}
			tone[tn] += (uint32_t)(G > 64 ? G - 64 : 0);
			tonen[tn]++;
'''),
    ("""					nn++;
				}
			}
		}
	}
	s_dark[0] = dr0;
""", """					nn++;
				}
			}
		}
		const uint32_t ty = 17 * ((ry * 12 + rh / 2) / rh);     /* (mk_ltm.py) */
		for (uint32_t i = 0; i < 17; i++) {
			s_tone_sum[ty + i] += tone[i];
			s_tone_n[ty + i] += tonen[i];
		}
	}
	isp_tone(front != 0);
	s_dark[0] = dr0;
"""),
])
print("ok")
