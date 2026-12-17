"""lavender: the camera frame's conversion with NEON and a real demosaic (patch 1478).

The software ISP took one 2x2 Bayer cell for an output pixel, the nearest one: a 2000x1500 sensor frame gave 1000x750
cells, doubled up to 1080p and to the 12 MP stills - stair-stepped edges with colour fringes - and a scalar loop with
three table reads a cell kept five cores busy ~12 ms a frame, the larger part of the camera's heat. Now
(LavenderIspNeon.h) every sensor sample counts: gain and a 10-bit square-root gamma on the raw samples (its linear foot
meets the curve; the old table jumped from 12 to 31 there), bilinear demosaic of the 8-bit result, YCbCr with the same
matrices, then bilinear scaling to the output. (Demosaic before the gamma, three gammas a pixel, looked the same and
cost more than the old loop: run in1217a.) Same statistics for the exposure, white balance (every 8th line pair, every other cell)
and autofocus. tests/ispneon.cpp compares it with a scalar model, natively on arm64. Boot-arg lv_cam_neon=0: the old
conversion, which also stays for geometries ispn_can() refuses.

usage: python mk_ispneon.py XNU_TREE
"""
import os
import sys

T = sys.argv[1]
H = os.path.dirname(os.path.abspath(__file__))


def edit(p, pairs):
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:70])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


with open(T + '/iokit/Kernel/arm/LavenderIspNeon.h', 'w', newline='\n') as f:
    f.write(open(H + '/LavenderIspNeon.h', newline='').read())

edit(T + '/iokit/Kernel/arm/LavenderNeon.cpp', [
    ('#include "LavenderM2Neon.h"\n', '#include "LavenderM2Neon.h"\n#include "LavenderIspNeon.h"     /* lavender (mk_ispneon.py) */\n'),
    ('''
extern "C" {
''', '''
/* lavender (mk_ispneon.py): one frame at a time, a scratch for every band */
static struct ispn_job s_ispn;
static struct ispn_scratch s_ispn_t[8];

extern "C" {
bool lv_ispn_begin(const uint8_t *raw, const uint32_t *geo, const uint32_t *gain, const uint32_t *af, uint32_t awr,
    uint32_t awb, bool front, bool full, bool m709);
void lv_ispn_band(unsigned k, uint32_t y0, uint32_t y1, uint64_t *st, ispn_out out, void *ctx);
void lv_neon_rev(uint8_t *d, const uint8_t *s, uint32_t n, bool pairs);

/* geo: raw w, h, line bytes; the part used x, y, w, h; output w, h */
bool
lv_ispn_begin(const uint8_t *raw, const uint32_t *geo, const uint32_t *gain, const uint32_t *af, uint32_t awr,
    uint32_t awb, bool front, bool full, bool m709)
{
	struct ispn_job *j = &s_ispn;
	if (!ispn_can(geo[0], geo[1], geo[5], geo[6], geo[7], geo[8])) {
		return false;
	}
	j->raw = raw;
	j->rw = geo[0];
	j->rh = geo[1];
	j->rs = geo[2];
	j->rx0 = geo[3];
	j->ry0 = geo[4];
	j->rwu = geo[5];
	j->rhu = geo[6];
	j->W = geo[7];
	j->H = geo[8];
	j->front = front;
	j->full = full;
	j->m709 = m709;
	j->gain[0] = gain[0];
	j->gain[1] = gain[1];
	j->gain[2] = gain[2];
	j->ax0 = af[0];
	j->ax1 = af[1];
	j->ay0 = af[2];
	j->ay1 = af[3];
	j->awr = awr;
	j->awb = awb;
	ispn_prepare(j);
	return true;
}

void
lv_ispn_band(unsigned k, uint32_t y0, uint32_t y1, uint64_t *st, ispn_out out, void *ctx)
{
	struct ispn_stats s;
	ispn_band(&s_ispn, &s_ispn_t[k & 7], y0, y1, &s, out, ctx);
	memcpy(st, &s, sizeof(s));
}

/* n bytes (a multiple of 16) backwards, as bytes or as pairs */
void
lv_neon_rev(uint8_t *d, const uint8_t *s, uint32_t n, bool pairs)
{
	for (uint32_t x = 0; x < n; x += 16) {
		const uint8x16_t v = vld1q_u8(s + x);
		const uint8x16_t r = pairs ? vreinterpretq_u8_u16(vrev64q_u16(vreinterpretq_u16_u8(v))) : vrev64q_u8(v);
		vst1q_u8(d + n - 16 - x, vextq_u8(r, r, 8));
	}
}
'''),
])

edit(T + '/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''	uint8_t *va2;                           /* lavender (mk_ispdual.py): a second image of the same size and format */
''', '''	bool neon;                              /* lavender (mk_ispneon.py): LavenderNeon.cpp does this frame */
	uint8_t *va2;                           /* lavender (mk_ispdual.py): a second image of the same size and format */
'''),
    ('''/* lavender (mk_frontrot.py): the front camera's rows written turned by 180 degrees (lv_cam_front_rot) */
''', '''/* lavender (mk_ispneon.py), LavenderNeon.cpp */
typedef void (*ispn_out)(void *ctx, uint32_t y, const uint8_t *yo, const uint8_t *co);
extern "C" bool lv_ispn_begin(const uint8_t *raw, const uint32_t *geo, const uint32_t *gain, const uint32_t *af, uint32_t awr,
    uint32_t awb, bool front, bool full, bool m709);
extern "C" void lv_ispn_band(unsigned k, uint32_t y0, uint32_t y1, uint64_t *st, ispn_out out, void *ctx);
extern "C" void lv_neon_rev(uint8_t *d, const uint8_t *s, uint32_t n, bool pairs);
static uint32_t s_cam_neon = 1;         /* lv_cam_neon=0: the scalar conversion */

/* lavender (mk_frontrot.py): the front camera's rows written turned by 180 degrees (lv_cam_front_rot) */
'''),
    ('''	uint8_t *yd = va + yp->offset + (uint64_t)(H - 1 - y) * yp->bytesPerRow;
''', '''	uint8_t *yd = va + yp->offset + (uint64_t)(H - 1 - y) * yp->bytesPerRow;
	if (s_job.neon && (W & 15) == 0) {      /* (mk_ispneon.py) */
		lv_neon_rev(yd, yo, W, false);
		if ((y & 1) == 0) {
			lv_neon_rev(va + cp->offset + (uint64_t)((H - 1 - y) / 2) * cp->bytesPerRow, co, W, true);
		}
		return;
	}
'''),
    ('''static void
isp_band(unsigned k)
{
''', '''static void
isp_neon_out(void *, uint32_t y, const uint8_t *yo, const uint8_t *co)
{
	const bool rot = s_job.front != 0 && s_front_rot != 0;
	isp_row_out(s_job.va, s_job.yp, s_job.cp, y, s_job.W, s_job.H, yo, co, rot);
	if (s_job.va2 != NULL) {
		isp_row_out(s_job.va2, s_job.yp2, s_job.cp2, y, s_job.W, s_job.H, yo, co, rot);
	}
}

static void
isp_band(unsigned k)
{
	if (s_job.neon) {                       /* lavender (mk_ispneon.py) */
		uint64_t st[14];                /* struct ispn_stats */
		lv_ispn_band(k, s_band_y[k], s_band_y[k + 1], st, isp_neon_out, NULL);
		s_band_out[k].ysum = st[0];
		s_band_out[k].gsum = st[1];
		s_band_out[k].gn = st[2];
		s_band_out[k].asum = st[3];
		s_band_out[k].asumY = st[4];
		s_band_out[k].an = st[5];
		s_band_out[k].wr = st[6];
		s_band_out[k].wg = st[7];
		s_band_out[k].wb = st[8];
		s_band_out[k].wn = st[9];
		s_band_out[k].nr = st[10];
		s_band_out[k].ng = st[11];
		s_band_out[k].nb = st[12];
		s_band_out[k].nn = st[13];
		return;
	}
'''),
    ('''	uint32_t workers = s_band_threads;
''', '''	{                                       /* lavender (mk_ispneon.py) */
		const uint32_t geo[9] = { rw, rh, rs, rx0, ry0, rwu, rhu, W, H };
		const uint32_t g3[3] = { (uint32_t)gr, (uint32_t)gg, (uint32_t)gb };
		const uint32_t af[4] = { s_job.ax0, s_job.ax1, s_job.ay0, s_job.ay1 };
		s_job.neon = s_cam_neon != 0 && lv_ispn_begin(raw, geo, g3, af, s_cam_wb_r, s_cam_wb_b, front != 0, full,
		    !full && s_isp_709 != 0);
	}
	uint32_t workers = s_band_threads;
'''),
    ('''		LOG("camera frame %u: raw %u (%ux%u) -> %ux%u %s in %llu ms (%u bands), luma''', '''		LOG("camera frame %u: raw %u (%ux%u) -> %ux%u %s in %llu us (%u bands%s), luma'''),
    ('''full ? "420f" : "420v", ns / 1000000, s_job.bands,''', '''full ? "420f" : "420v", ns / 1000, s_job.bands, s_job.neon ? ", NEON" : "",'''),
    ('''	PE_parse_boot_argn("lv_cam_bands", &s_cam_bands, sizeof(s_cam_bands));
''', '''	PE_parse_boot_argn("lv_cam_bands", &s_cam_bands, sizeof(s_cam_bands));
	PE_parse_boot_argn("lv_cam_neon", &s_cam_neon, sizeof(s_cam_neon));     /* (mk_ispneon.py) */
'''),
])
print('mk_ispneon: ok')
