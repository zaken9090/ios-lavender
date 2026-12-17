/*
 * lavender (mk_ispneon.py): the camera frame's conversion with NEON: RAW10 Bayer -> 4:2:0, bilinear demosaic at the
 * sensor's full resolution, white balance and gain, gamma, YCbCr, bilinear scaling to the output. A row at a time;
 * no kernel headers here (LavenderNeon.cpp, tests/ispneon.cpp).
 */
#ifndef LAVENDER_ISP_NEON_H
#define LAVENDER_ISP_NEON_H
#include <stdint.h>
#include <string.h>
#include <arm_neon.h>

#define ISPN_MAXW 4096                  /* raw and output width */
#define ISPN_PAD 32                     /* samples of a row buffer before and after the row */

struct ispn_h8 {                        /* eight output samples of a scaled row */
	uint16_t base;
	uint8_t l[8], r[8], wl[8], wr[8];       /* their left and right source samples from base, weights / 128 */
};

/* one frame's parameters; the same for all bands */
struct ispn_job {
	const uint8_t *raw;
	uint32_t rw, rh, rs;                    /* raw size, bytes a line */
	uint32_t rx0, ry0, rwu, rhu;            /* the part used */
	uint32_t W, H;                          /* output */
	bool front, full, m709;
	uint32_t gain[3];                       /* R G B: digital gain x white balance, 1.0 = 65536 */
	uint32_t ax0, ax1, ay0, ay1;            /* the AF window, output samples */
	uint32_t awr, awb;                      /* the white balance in force / 256 (the near-grey test) */
	/* set by ispn_prepare */
	int16_t gm[3];
	int gk[3];
	uint8_t glow[64], gbase[64], gstep[64];
	uint32_t geo[4];
	struct ispn_h8 hy[ISPN_MAXW / 8], hc[ISPN_MAXW / 16];
};

struct ispn_stats {
	uint64_t ysum, gsum, gn, asum, asumY, an, wr, wg, wb, wn, nr, ng, nb, nn;
};

struct ispn_scratch {
	uint16_t u[3][ISPN_MAXW + 2 * ISPN_PAD];        /* unpacked raw lines */
	uint8_t y[ISPN_MAXW + 2 * ISPN_PAD], cb[ISPN_MAXW / 2 + 2 * ISPN_PAD], cr[ISPN_MAXW / 2 + 2 * ISPN_PAD];
	uint8_t hy[2][ISPN_MAXW + ISPN_PAD], hc[3][ISPN_MAXW + ISPN_PAD];
	uint8_t yo[ISPN_MAXW + ISPN_PAD];
	uint32_t ur[3], yr[2], cr_r[3];                 /* which raw line each buffer holds */
};

typedef void (*ispn_out)(void *ctx, uint32_t y, const uint8_t *yo, const uint8_t *co);

static inline uint32_t
ispn_sqrt(uint32_t v)
{
	uint32_t r = 0;
	while ((r + 1) * (r + 1) <= v) {
		r++;
	}
	return r;
}

static void
ispn_htab(struct ispn_h8 *t, uint32_t n, uint32_t x0, uint32_t used, uint32_t last)
{
	for (uint32_t i = 0; i < n; i += 8, t++) {
		for (uint32_t k = 0; k < 8; k++) {
			const uint32_t at = i + k < n ? i + k : n - 1;
			/* the centre of output sample at, in 128ths of a source sample */
			int64_t p = ((int64_t)(2 * at + 1) * used * 64) / n - 64 + (int64_t)x0 * 128;
			p = p < 0 ? 0 : p > (int64_t)last * 128 ? (int64_t)last * 128 : p;
			const uint32_t s = (uint32_t)(p >> 7), w = (uint32_t)p & 127;
			if (k == 0) {
				t->base = (uint16_t)s;
			}
			t->l[k] = (uint8_t)(s - t->base);
			t->r[k] = (uint8_t)(s - t->base + (w != 0));
			t->wl[k] = (uint8_t)(128 - w);
			t->wr[k] = (uint8_t)w;
		}
	}
}

/* can this code do the job? (a step of at most 1.8 source samples: eight outputs within 16 bytes) */
static inline bool
ispn_can(uint32_t rw, uint32_t rh, uint32_t rwu, uint32_t rhu, uint32_t W, uint32_t H)
{
	return W >= 64 && H >= 16 && W <= ISPN_MAXW && rw <= ISPN_MAXW && (W & 15) == 0 && (H & 1) == 0 && (rw & 15) == 0 && (rh & 1) == 0 && rh >= 16 &&
	       rwu * 10 <= W * 18 && rhu <= 4 * H;
}

static void
ispn_prepare(struct ispn_job *j)
{
	for (int c = 0; c < 3; c++) {
		/* o10 = v12 x gain / 65536 / 4 ... as (v12 << 3) x gm / 32768, shifted up by gk (gm below 32768) */
		uint32_t g = j->gain[c] >> 6;           /* (v10 - 64) x gain >> 18 is the 8-bit value; x 4 for 10 bits */
		int k = 0;
		while (g > 32767 && k < 7) {
			g >>= 1;
			k++;
		}
		j->gm[c] = (int16_t)(g > 32767 ? 32767 : g);
		j->gk[c] = k;
	}
	if (j->gbase[63] == 0) {
		/* 10-bit linear -> 8-bit: a square root (about x^(1/2.2)) with a linear foot that meets it */
		for (uint32_t o = 0; o < 64; o++) {
			j->glow[o] = (uint8_t)(o < 16 ? 2 * o : (ispn_sqrt(255 * o) + 1) / 2);   /* sqrt(255 o / 4) */
		}
		for (uint32_t h = 4; h < 64; h++) {
			const uint32_t a = (ispn_sqrt(255 * h * 16) + 1) / 2, b = (ispn_sqrt(255 * (h + 1) * 16) + 1) / 2;
			j->gbase[h] = (uint8_t)(a > 255 ? 255 : a);
			j->gstep[h] = (uint8_t)((b > 255 ? 255 : b) - j->gbase[h]);
		}
	}
	const uint32_t geo[4] = { j->rx0 << 16 | j->rwu, j->W, j->rw, 1 };
	if (memcmp(geo, j->geo, sizeof(geo)) != 0) {
		memcpy(j->geo, geo, sizeof(geo));
		ispn_htab(j->hy, j->W, j->rx0, j->rwu, j->rw - 1);
		ispn_htab(j->hc, j->W / 2, j->rx0 / 2, j->rwu / 2, j->rw / 2 - 1);
	}
}

/* RAW10 (4 samples in 5 bytes) -> 16 bits, n a multiple of 8; the row's two samples at each end mirrored outside */
static inline void
ispn_unpack(uint16_t *d, const uint8_t *s, uint32_t n)
{
	static const uint8_t hi[16] = { 0, 255, 1, 255, 2, 255, 3, 255, 5, 255, 6, 255, 7, 255, 8, 255 };
	static const uint8_t lo[16] = { 4, 255, 4, 255, 4, 255, 4, 255, 9, 255, 9, 255, 9, 255, 9, 255 };
	static const int16_t sh[8] = { 0, -2, -4, -6, 0, -2, -4, -6 };
	const uint8x16_t th = vld1q_u8(hi), tl = vld1q_u8(lo);
	const int16x8_t vs = vld1q_s16(sh);
	const uint16x8_t three = vdupq_n_u16(3);
	uint32_t x = 0;
	for (; x + 16 <= n; x += 8, s += 10) {
		const uint8x16_t v = vld1q_u8(s);
		const uint16x8_t h = vshlq_n_u16(vreinterpretq_u16_u8(vqtbl1q_u8(v, th)), 2);
		const uint16x8_t l = vandq_u16(vshlq_u16(vreinterpretq_u16_u8(vqtbl1q_u8(v, tl)), vs), three);
		vst1q_u16(d + x, vorrq_u16(h, l));
	}
	for (; x < n; x += 4, s += 5) {
		for (uint32_t k = 0; k < 4; k++) {
			d[x + k] = (uint16_t)(s[k] << 2 | ((s[4] >> (2 * k)) & 3));
		}
	}
	d[-1] = d[1];
	d[-2] = d[0];
	d[n] = d[n - 2];
	d[n + 1] = d[n - 1];
}

/* 12-bit values (4 x raw) less black, times the gain -> 10 bits (saturated later, 0..32767 here) */
static inline int16x8_t
ispn_lin(uint16x8_t v, int16_t gm, int16x8_t gk)
{
	const int16x8_t b = vreinterpretq_s16_u16(vqsubq_u16(v, vdupq_n_u16(256)));
	return vqshlq_s16(vqdmulhq_n_s16(vshlq_n_s16(b, 3), gm), gk);
}

struct ispn_gam {
	uint8x16x4_t low, base, step;
};

/* 2 x 8 10-bit linear values -> 16 gamma-coded bytes */
static inline uint8x16_t
ispn_gamma(int16x8_t a, int16x8_t b, const struct ispn_gam *g)
{
	const int16x8_t top = vdupq_n_s16(1023);
	const uint16x8_t ua = vreinterpretq_u16_s16(vminq_s16(a, top)), ub = vreinterpretq_u16_s16(vminq_s16(b, top));
	const uint8x16_t h = vshrn_high_n_u16(vshrn_n_u16(ua, 4), ub, 4);
	const uint8x16_t f = vandq_u8(vmovn_high_u16(vmovn_u16(ua), ub), vdupq_n_u8(15));
	const uint8x16_t lo = vqmovn_high_u16(vqmovn_u16(ua), ub);
	uint8x16_t y = vqtbl4q_u8(g->base, h);
	y = vaddq_u8(y, vshrq_n_u8(vmlaq_u8(vdupq_n_u8(8), vqtbl4q_u8(g->step, h), f), 4));
	/* below 64 the table of every value; h is below 4 there: its own table holds 0, and only the rounding 8 >> 4 = 0 */
	return vorrq_u8(y, vqtbl4q_u8(g->low, lo));
}

/*
 * One raw line r to luma (whole width) and, when asked, chroma (one pair for two samples): the line and its neighbours
 * u0 (above), u1, u2 (below). gfirst: a green sample first; xr: the line's other colour is red.
 */
static inline void
ispn_row(const struct ispn_job *j, const uint16_t *u0, const uint16_t *u1, const uint16_t *u2, bool gfirst, bool xr,
    uint8_t *y, uint8_t *cb, uint8_t *cr, uint64_t *gsum)
{
	static const uint16_t even[8] = { 0xffff, 0, 0xffff, 0, 0xffff, 0, 0xffff, 0 };
	const uint16x8_t ev = vld1q_u16(even), gm = gfirst ? ev : vmvnq_u16(ev);      /* where the greens are */
	struct ispn_gam g;
	g.low = vld1q_u8_x4(j->glow);
	g.base = vld1q_u8_x4(j->gbase);
	g.step = vld1q_u8_x4(j->gstep);
	const int ix = xr ? 0 : 2, io = xr ? 2 : 0;
	const int16x8_t kx = vdupq_n_s16((int16_t)j->gk[ix]), kg = vdupq_n_s16((int16_t)j->gk[1]), ko = vdupq_n_s16((int16_t)j->gk[io]);
	/* luma: full range BT.601, video range BT.709 (or 601) x 220 / 256, plus 16 */
	const uint8x8_t yr = vdup_n_u8(j->full ? 77 : j->m709 ? 47 : 66), yg = vdup_n_u8(j->full ? 150 : j->m709 ? 157 : 129);
	const uint8x8_t yb = vdup_n_u8(j->full ? 29 : j->m709 ? 16 : 25);
	const uint8x16_t yo = vdupq_n_u8(j->full ? 0 : 16);
	const int16_t br = j->full ? -43 : j->m709 ? -25 : -38, bg = j->full ? -85 : j->m709 ? -87 : -74, bb = -(br + bg);
	const int16_t rg = j->full ? -107 : j->m709 ? -102 : -94, rb = j->full ? -21 : j->m709 ? -10 : -18, rr = -(rg + rb);
	uint32x4_t gs = vdupq_n_u32(0);
	for (uint32_t x = 0; x < j->rw; x += 16) {
		int16x8_t lx[2], lg[2], lo[2];
		for (int k = 0; k < 2; k++) {
			const uint16_t *a = u0 + x + 8 * k, *c = u1 + x + 8 * k, *b = u2 + x + 8 * k;
			const uint16x8_t m = vld1q_u16(c), c4 = vshlq_n_u16(m, 2);
			const uint16x8_t h = vaddq_u16(vld1q_u16(c - 1), vld1q_u16(c + 1));
			const uint16x8_t v = vaddq_u16(vld1q_u16(a), vld1q_u16(b));
			const uint16x8_t d = vaddq_u16(vaddq_u16(vld1q_u16(a - 1), vld1q_u16(a + 1)),
			    vaddq_u16(vld1q_u16(b - 1), vld1q_u16(b + 1)));
			const uint16x8_t G = vbslq_u16(gm, c4, vaddq_u16(h, v));
			const uint16x8_t X = vbslq_u16(gm, vshlq_n_u16(h, 1), c4);
			const uint16x8_t O = vbslq_u16(gm, vshlq_n_u16(v, 1), d);
			gs = vpadalq_u16(gs, vqsubq_u16(G, vdupq_n_u16(256)));
			lx[k] = ispn_lin(X, j->gm[ix], kx);
			lg[k] = ispn_lin(G, j->gm[1], kg);
			lo[k] = ispn_lin(O, j->gm[io], ko);
		}
		const uint8x16_t gx = ispn_gamma(lx[0], lx[1], &g), gg = ispn_gamma(lg[0], lg[1], &g), go = ispn_gamma(lo[0], lo[1], &g);
		const uint8x16_t R = xr ? gx : go, B = xr ? go : gx;
		const uint16x8_t ya = vmlal_u8(vmlal_u8(vmull_u8(vget_low_u8(R), yr), vget_low_u8(gg), yg), vget_low_u8(B), yb);
		const uint16x8_t yc = vmlal_u8(vmlal_u8(vmull_u8(vget_high_u8(R), yr), vget_high_u8(gg), yg), vget_high_u8(B), yb);
		vst1q_u8(y + x, vaddq_u8(vcombine_u8(vshrn_n_u16(ya, 8), vshrn_n_u16(yc, 8)), yo));
		if (cb != NULL) {
			/* the mean of two samples, then the matrix in 16 bits (128 x 255 at most) */
			const int16x8_t r2 = vreinterpretq_s16_u16(vrshrq_n_u16(vpaddlq_u8(R), 1));
			const int16x8_t g2 = vreinterpretq_s16_u16(vrshrq_n_u16(vpaddlq_u8(gg), 1));
			const int16x8_t b2 = vreinterpretq_s16_u16(vrshrq_n_u16(vpaddlq_u8(B), 1));
			const int16x8_t pb = vmlaq_n_s16(vmlaq_n_s16(vmulq_n_s16(r2, br), g2, bg), b2, bb);
			const int16x8_t pr = vmlaq_n_s16(vmlaq_n_s16(vmulq_n_s16(r2, rr), g2, rg), b2, rb);
			vst1_u8(cb + x / 2, vqmovun_s16(vaddq_s16(vshrq_n_s16(pb, 8), vdupq_n_s16(128))));
			vst1_u8(cr + x / 2, vqmovun_s16(vaddq_s16(vshrq_n_s16(pr, 8), vdupq_n_s16(128))));
		}
	}
	*gsum += vaddlvq_u32(gs) / 4;
}

static inline uint8x8_t
ispn_h8(const uint8_t *s, const struct ispn_h8 *t)
{
	const uint8x16_t v = vld1q_u8(s + t->base);
	const uint16x8_t p = vmlal_u8(vmull_u8(vqtbl1_u8(v, vld1_u8(t->l)), vld1_u8(t->wl)), vqtbl1_u8(v, vld1_u8(t->r)), vld1_u8(t->wr));
	return vrshrn_n_u16(p, 7);
}

/* |y[x] + y[x + 1] - y[x - 2] - y[x - 3]| squared where above 6, over the window */
static inline void
ispn_sharp(const uint8_t *y, uint32_t x0, uint32_t x1, struct ispn_stats *st)
{
	uint32_t x = x0;
	uint64_t s = 0, l = 0;
	for (; x + 8 <= x1; x += 8) {
		const uint16x8_t a = vaddl_u8(vld1_u8(y + x), vld1_u8(y + x + 1)), b = vaddl_u8(vld1_u8(y + x - 2), vld1_u8(y + x - 3));
		uint16x8_t d = vabdq_u16(a, b);
		d = vandq_u16(d, vcgtq_u16(d, vdupq_n_u16(6)));
		s += vaddvq_u32(vmlal_high_u16(vmull_u16(vget_low_u16(d), vget_low_u16(d)), d, d));
		l += vaddlv_u8(vld1_u8(y + x));
	}
	for (; x < x1; x++) {
		int d = (int)y[x] + (int)y[x + 1] - (int)y[x - 2] - (int)y[x - 3];
		d = d < 0 ? -d : d;
		s += d > 6 ? (uint32_t)(d * d) : 0;
		l += y[x];
	}
	st->asum += s;
	st->asumY += l;
	st->an += x1 - x0;
}

/* the white balance's cells of raw lines r (even), r + 1: every other cell */
static inline void
ispn_awb(const struct ispn_job *j, const uint16_t *e, const uint16_t *o, struct ispn_stats *st)
{
	for (uint32_t x = 0; x + 1 < j->rw; x += 4) {
		const int p00 = e[x], p01 = e[x + 1], p10 = o[x], p11 = o[x + 1];
		int R, G, B;
		if (j->front) {
			B = p00; G = (p01 + p10) >> 1; R = p11;
		} else {
			G = (p00 + p11) >> 1; R = p01; B = p10;
		}
		if (G <= 96 || G >= 960 || R >= 960 || B >= 960) {
			continue;
		}
		const int r = R > 64 ? R - 64 : 0, g = G - 64, b = B > 64 ? B - 64 : 0;
		st->wr += (uint32_t)r;
		st->wg += (uint32_t)g;
		st->wb += (uint32_t)b;
		st->wn++;
		const int dr = (int)(((uint32_t)r * j->awr) >> 8) - g, db = (int)(((uint32_t)b * j->awb) >> 8) - g;
		if (4 * (dr < 0 ? -dr : dr) < g && 4 * (db < 0 ? -db : db) < g) {
			st->nr += (uint32_t)r;
			st->ng += (uint32_t)g;
			st->nb += (uint32_t)b;
			st->nn++;
		}
	}
}

static inline const uint16_t *
ispn_line(const struct ispn_job *j, struct ispn_scratch *t, int32_t r)
{
	r = r < 0 ? 1 : r >= (int32_t)j->rh ? (int32_t)j->rh - 2 : r;        /* outside: the line of the same colours */
	const uint32_t k = (uint32_t)r % 3;
	if (t->ur[k] != (uint32_t)r) {
		ispn_unpack(t->u[k] + ISPN_PAD, j->raw + (uint64_t)(uint32_t)r * j->rs, j->rw);
		t->ur[k] = (uint32_t)r;
	}
	return t->u[k] + ISPN_PAD;
}

/* raw line r converted and scaled to the output's width: luma into slot r % 2, chroma (if asked) into slot r % 3 */
static inline void
ispn_make(const struct ispn_job *j, struct ispn_scratch *t, uint32_t r, bool chroma, struct ispn_stats *st)
{
	const bool needy = t->yr[r % 2] != r, needc = chroma && t->cr_r[r % 3] != r;
	if (!needy && !needc) {
		return;
	}
	const uint16_t *u1 = ispn_line(j, t, (int32_t)r), *u0 = ispn_line(j, t, (int32_t)r - 1), *u2 = ispn_line(j, t, (int32_t)r + 1);
	uint64_t gs = 0;
	uint8_t *y = t->y + ISPN_PAD, *cb = t->cb + ISPN_PAD, *cr = t->cr + ISPN_PAD;
	const bool odd = (r & 1) != 0;
	/* main GRBG: even G R, odd B G; front BGGR: even B G, odd G R */
	ispn_row(j, u0, u1, u2, j->front ? odd : !odd, j->front ? odd : !odd, y, needc ? cb : NULL, cr, &gs);
	if (needy) {
		st->gsum += gs;
		st->gn += j->rw;
		if ((r & 15) == 0 && r + 1 < j->rh) {
			ispn_awb(j, u1, u2, st);
		}
		uint8_t *d = t->hy[r % 2];
		for (uint32_t i = 0; i < j->W / 8; i++) {
			vst1_u8(d + 8 * i, ispn_h8(y, &j->hy[i]));
		}
		t->yr[r % 2] = r;
	}
	if (needc) {
		uint8_t *d = t->hc[r % 3];
		for (uint32_t i = 0; i < j->W / 16; i++) {
			uint8x8x2_t v;
			v.val[0] = ispn_h8(cb, &j->hc[i]);
			v.val[1] = ispn_h8(cr, &j->hc[i]);
			vst2_u8(d + 16 * i, v);
		}
		t->cr_r[r % 3] = r;
	}
}

/* the output row y's place in raw lines, 128ths */
static inline uint32_t
ispn_vpos(const struct ispn_job *j, uint32_t y2)        /* y2: twice the row plus 1 = its centre */
{
	int64_t p = ((int64_t)y2 * j->rhu * 64) / j->H - 64 + (int64_t)j->ry0 * 128;
	const int64_t last = (int64_t)(j->rh - 1) * 128;
	return (uint32_t)(p < 0 ? 0 : p > last ? last : p);
}

/* output rows y0 .. y1 (y0 even) */
static void
ispn_band(const struct ispn_job *j, struct ispn_scratch *t, uint32_t y0, uint32_t y1, struct ispn_stats *st, ispn_out out, void *ctx)
{
	memset(st, 0, sizeof(*st));
	memset(t->ur, 0xff, sizeof(t->ur));
	memset(t->yr, 0xff, sizeof(t->yr));
	memset(t->cr_r, 0xff, sizeof(t->cr_r));
	for (uint32_t y = y0; y < y1; y++) {
		const uint32_t p = ispn_vpos(j, 2 * y + 1), ra = p >> 7, w = p & 127;
		const uint8_t *co = NULL;
		uint32_t rc = ~0u;
		if ((y & 1) == 0) {                     /* chroma: the line nearest the middle of rows y, y + 1 */
			rc = (ispn_vpos(j, 2 * y + 2) + 64) >> 7;
			rc = rc >= j->rh ? j->rh - 1 : rc;
		}
		ispn_make(j, t, ra, rc == ra, st);
		const uint8_t *a = t->hy[ra % 2], *yo = a;
		if (w != 0) {
			ispn_make(j, t, ra + 1, rc == ra + 1, st);
			const uint8_t *b = t->hy[(ra + 1) % 2];
			const uint8x8_t wa = vdup_n_u8((uint8_t)(128 - w)), wb = vdup_n_u8((uint8_t)w);
			for (uint32_t x = 0; x < j->W; x += 16) {
				const uint8x16_t va = vld1q_u8(a + x), vb = vld1q_u8(b + x);
				const uint16x8_t l = vmlal_u8(vmull_u8(vget_low_u8(va), wa), vget_low_u8(vb), wb);
				const uint16x8_t h = vmlal_u8(vmull_u8(vget_high_u8(va), wa), vget_high_u8(vb), wb);
				vst1q_u8(t->yo + x, vcombine_u8(vrshrn_n_u16(l, 7), vrshrn_n_u16(h, 7)));
			}
			yo = t->yo;
		}
		if (rc != ~0u) {
			if (t->cr_r[rc % 3] != rc) {            /* (a line no luma row of this one needed) */
				struct ispn_stats none;
				memset(&none, 0, sizeof(none));
				const uint32_t keep = t->yr[rc % 2];
				t->yr[rc % 2] = rc;             /* chroma only: the luma slot stays as it is */
				ispn_make(j, t, rc, true, &none);
				t->yr[rc % 2] = keep;
			}
			co = t->hc[rc % 3];
		}
		uint32x4_t ys = vdupq_n_u32(0);
		for (uint32_t x = 0; x < j->W; x += 16) {
			ys = vpadalq_u16(ys, vpaddlq_u8(vld1q_u8(yo + x)));
		}
		st->ysum += vaddlvq_u32(ys);
		if (y >= j->ay0 && y < j->ay1 && (y & 1) == 0) {
			ispn_sharp(yo, j->ax0, j->ax1, st);
		}
		out(ctx, y, yo, co);
	}
	if (!j->full) {                         /* the mean in full range, as the exposure control wants it */
		const uint64_t off = 16ull * j->W * (y1 - y0);
		st->ysum = st->ysum > off ? (st->ysum - off) * 256 / 220 : 0;
	}
}
#endif
