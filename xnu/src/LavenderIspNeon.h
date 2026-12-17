/*
 * lavender (mk_ispneon.py): the camera frame's conversion with NEON: RAW10 Bayer -> white balance, gain and gamma on
 * the raw samples (one a pixel), bilinear demosaic of the 8-bit result at the sensor's full resolution, YCbCr, bilinear
 * scaling to the output. A row at a time; no kernel headers here (LavenderNeon.cpp, tests/ispneon.cpp).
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
	bool front, full;
	int16_t col[7];                         /* ispn_colour */
	int16_t nr[2];                          /* (mk_ispcnr.py) the colour noise filter's limits for Cb, Cr; 0: off */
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
	uint8_t u[3][ISPN_MAXW + 2 * ISPN_PAD];         /* raw lines, gamma-coded */
	uint16_t aw[2][ISPN_MAXW + ISPN_PAD];           /* a line pair unpacked for the white balance */
	uint8_t y[ISPN_MAXW + 2 * ISPN_PAD], cb[ISPN_MAXW / 2 + 2 * ISPN_PAD], cr[ISPN_MAXW / 2 + 2 * ISPN_PAD];
	uint8_t hy[2][ISPN_MAXW + ISPN_PAD], hc[3][ISPN_MAXW + ISPN_PAD];
	uint8_t yo[ISPN_MAXW + ISPN_PAD];
	int16_t nf[ISPN_MAXW + ISPN_PAD];               /* the filter down the rows, sixteenths */
	uint8_t nc[ISPN_MAXW + 2 * ISPN_PAD], no[ISPN_MAXW + ISPN_PAD];
	bool nset;
	uint32_t ur[3], yr[2], cr_r[3];                 /* which raw line each buffer holds */
};

typedef void (*ispn_out)(void *ctx, uint32_t y, const uint8_t *yo, const uint8_t *co);

/*
 * lavender (mk_ispccm.py): the sensor's colour matrix m (4096ths, each row's sum 4096; on the gamma-coded values) and
 * RGB -> YCbCr as one step. col: the weights of R, G, B in luma (128ths), then of R - G and B - G in Cb and in Cr (4096ths).
 */
static inline void
ispn_colour(const int32_t *m, bool full, bool m709, int16_t *col)
{
	const int32_t ky[3] = { m709 ? 871 : 1225, m709 ? 2929 : 2404, m709 ? 296 : 467 };
	int32_t kb = m709 ? 2207 : 2311, kr = m709 ? 2601 : 2922, w[3];         /* 1 / (2 - 2 ky[2]), 1 / (2 - 2 ky[0]) */
	if (!full) {
		kb = (kb * 224 + 127) / 255;
		kr = (kr * 224 + 127) / 255;
	}
	for (int c = 0; c < 3; c++) {
		w[c] = (ky[0] * m[c] + ky[1] * m[3 + c] + ky[2] * m[6 + c] + 2048) >> 12;
	}
	const int32_t top = full ? 128 : 110;
	col[0] = (int16_t)((w[0] * top + 2048) >> 12);
	col[2] = (int16_t)((w[2] * top + 2048) >> 12);
	col[1] = (int16_t)(top - col[0] - col[2]);
	col[3] = (int16_t)((kb * (m[6] - w[0]) + 2048) >> 12);
	col[4] = (int16_t)((kb * (m[8] - w[2]) + 2048) >> 12);
	col[5] = (int16_t)((kr * (m[0] - w[0]) + 2048) >> 12);
	col[6] = (int16_t)((kr * (m[2] - w[2]) + 2048) >> 12);
}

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
		/* o10 = (v10 - 64) x gain >> 16, as (v << 5) x gm / 32768 shifted up by gk (gm below 32768) */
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

struct ispn_unp {
	uint8x16_t th, tl;
	int16x8_t vs;
};

static inline struct ispn_unp
ispn_unp_init(void)
{
	static const uint8_t hi[16] = { 0, 255, 1, 255, 2, 255, 3, 255, 5, 255, 6, 255, 7, 255, 8, 255 };
	static const uint8_t lo[16] = { 4, 255, 4, 255, 4, 255, 4, 255, 9, 255, 9, 255, 9, 255, 9, 255 };
	static const int16_t sh[8] = { 0, -2, -4, -6, 0, -2, -4, -6 };
	const struct ispn_unp u = { vld1q_u8(hi), vld1q_u8(lo), vld1q_s16(sh) };
	return u;
}

/* RAW10 (4 samples in 5 bytes) -> 8 samples of 16 bits (16 bytes are read) */
static inline uint16x8_t
ispn_unp8(const uint8_t *s, const struct ispn_unp *u)
{
	const uint8x16_t v = vld1q_u8(s);
	const uint16x8_t h = vshlq_n_u16(vreinterpretq_u16_u8(vqtbl1q_u8(v, u->th)), 2);
	const uint16x8_t l = vshlq_u16(vreinterpretq_u16_u8(vqtbl1q_u8(v, u->tl)), u->vs);
	return vorrq_u16(h, vandq_u16(l, vdupq_n_u16(3)));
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
	const uint8x16_t f = vandq_u8(vuzp1q_u8(vreinterpretq_u8_u16(ua), vreinterpretq_u8_u16(ub)), vdupq_n_u8(15));
	const uint8x16_t lo = vqmovn_high_u16(vqmovn_u16(ua), ub);
	uint8x16_t y = vqtbl4q_u8(g->base, h);
	y = vsraq_n_u8(y, vmlaq_u8(vdupq_n_u8(8), vqtbl4q_u8(g->step, h), f), 4);
	/* below 64 the table of every value; h is below 4 there: its own table holds 0, and only the rounding 8 >> 4 = 0 */
	return vorrq_u8(y, vqtbl4q_u8(g->low, lo));
}

/*
 * One raw line to gamma-coded bytes, each sample with its colour's gain; the two samples at each end mirrored outside.
 * gfirst: a green sample first; ix: the gain of the line's other colour. gsum: the greens above black (10 bits).
 */
static inline void
ispn_code(const struct ispn_job *j, uint8_t *d, const uint8_t *s, bool gfirst, int ix, uint64_t *gsum)
{
	const struct ispn_unp un = ispn_unp_init();
	struct ispn_gam g;
	g.low = vld1q_u8_x4(j->glow);
	g.base = vld1q_u8_x4(j->gbase);
	g.step = vld1q_u8_x4(j->gstep);
	const int a = gfirst ? 1 : ix, b = gfirst ? ix : 1;
	const int16x8_t gm = vzip1q_s16(vdupq_n_s16(j->gm[a]), vdupq_n_s16(j->gm[b]));
	const int16x8_t gk = vzip1q_s16(vdupq_n_s16((int16_t)j->gk[a]), vdupq_n_s16((int16_t)j->gk[b]));
	const uint16x8_t green = vreinterpretq_u16_s16(vzip1q_s16(vdupq_n_s16(gfirst ? -1 : 0), vdupq_n_s16(gfirst ? 0 : -1)));
	const uint16x8_t black = vdupq_n_u16(64);
	const uint32_t n = j->rw;
	uint32x4_t gs = vdupq_n_u32(0);
	uint8_t tail[32];
	for (uint32_t x = 0; x < n; x += 16, s += 20) {
		const uint8_t *q = s;
		if (x + 16 == n) {                      /* 20 bytes left, 26 are read */
			memcpy(tail, s, 20);
			q = tail;
		}
		const uint16x8_t p0 = vqsubq_u16(ispn_unp8(q, &un), black), p1 = vqsubq_u16(ispn_unp8(q + 10, &un), black);
		if (gsum != NULL) {
			gs = vpadalq_u16(vpadalq_u16(gs, vandq_u16(p0, green)), vandq_u16(p1, green));
		}
		/* (v - 64) x gain >> 16, 10 bits: (v << 5) x gm / 32768, shifted up by gk */
		const int16x8_t l0 = vqshlq_s16(vqdmulhq_s16(vreinterpretq_s16_u16(vshlq_n_u16(p0, 5)), gm), gk);
		const int16x8_t l1 = vqshlq_s16(vqdmulhq_s16(vreinterpretq_s16_u16(vshlq_n_u16(p1, 5)), gm), gk);
		vst1q_u8(d + x, ispn_gamma(l0, l1, &g));
	}
	d[-1] = d[1];
	d[-2] = d[0];
	d[n] = d[n - 2];
	d[n + 1] = d[n - 1];
	if (gsum != NULL) {
		*gsum += vaddlvq_u32(gs);
	}
}

/*
 * One raw line r to luma (whole width) and, when asked, chroma (one pair for two samples): the coded line and its
 * neighbours u0 (above), u1, u2 (below). gfirst: a green sample first; xr: the line's other colour is red.
 */
static inline void
ispn_row(const struct ispn_job *j, const uint8_t *u0, const uint8_t *u1, const uint8_t *u2, bool gfirst, bool xr,
    uint8_t *y, uint8_t *cb, uint8_t *cr)
{
	const uint8x16_t gm = vreinterpretq_u8_u16(vdupq_n_u16(gfirst ? 0x00ff : 0xff00));   /* where the greens are */
	/* luma: the weights of ispn_colour; a negative one of red or blue is taken off afterwards */
	const int16_t *k = j->col;
	const uint8x8_t yr = vdup_n_u8((uint8_t)(k[0] > 0 ? k[0] : 0)), yg = vdup_n_u8((uint8_t)k[1]);
	const uint8x8_t yb = vdup_n_u8((uint8_t)(k[2] > 0 ? k[2] : 0));
	const uint8x8_t nr = vdup_n_u8((uint8_t)(k[0] < 0 ? -k[0] : 0)), nb = vdup_n_u8((uint8_t)(k[2] < 0 ? -k[2] : 0));
	const bool neg = k[0] < 0 || k[2] < 0;
	const uint8x16_t yo = vdupq_n_u8(j->full ? 0 : 16);
	uint8x16_t cp = vld1q_u8(u1 - 16), c = vld1q_u8(u1);
	uint8x16_t vp = vrhaddq_u8(vld1q_u8(u0 - 16), vld1q_u8(u2 - 16)), v = vrhaddq_u8(vld1q_u8(u0), vld1q_u8(u2));
	for (uint32_t x = 0; x < j->rw; x += 16) {
		const uint8x16_t cn = vld1q_u8(u1 + x + 16), vn = vrhaddq_u8(vld1q_u8(u0 + x + 16), vld1q_u8(u2 + x + 16));
		const uint8x16_t h = vrhaddq_u8(vextq_u8(cp, c, 15), vextq_u8(c, cn, 1));
		const uint8x16_t d = vrhaddq_u8(vextq_u8(vp, v, 15), vextq_u8(v, vn, 1));
		const uint8x16_t G = vbslq_u8(gm, c, vhaddq_u8(h, v));
		const uint8x16_t X = vbslq_u8(gm, h, c), O = vbslq_u8(gm, v, d);
		const uint8x16_t R = xr ? X : O, B = xr ? O : X;
		uint16x8_t ya = vmlal_u8(vmlal_u8(vmull_u8(vget_low_u8(R), yr), vget_low_u8(G), yg), vget_low_u8(B), yb);
		uint16x8_t yc = vmlal_u8(vmlal_u8(vmull_u8(vget_high_u8(R), yr), vget_high_u8(G), yg), vget_high_u8(B), yb);
		if (neg) {
			ya = vqsubq_u16(ya, vmlal_u8(vmull_u8(vget_low_u8(R), nr), vget_low_u8(B), nb));
			yc = vqsubq_u16(yc, vmlal_u8(vmull_u8(vget_high_u8(R), nr), vget_high_u8(B), nb));
		}
		vst1q_u8(y + x, vqaddq_u8(vqshrn_high_n_u16(vqshrn_n_u16(ya, 7), yc, 7), yo));
		if (cb != NULL) {
			/* the mean of two samples; their differences from green, x 8, by the weights */
			const int16x8_t g2 = vreinterpretq_s16_u16(vrshrq_n_u16(vpaddlq_u8(G), 1));
			const int16x8_t r2 = vshlq_n_s16(vsubq_s16(vreinterpretq_s16_u16(vrshrq_n_u16(vpaddlq_u8(R), 1)), g2), 3);
			const int16x8_t b2 = vshlq_n_s16(vsubq_s16(vreinterpretq_s16_u16(vrshrq_n_u16(vpaddlq_u8(B), 1)), g2), 3);
			const int16x8_t pb = vaddq_s16(vqrdmulhq_n_s16(r2, k[3]), vqrdmulhq_n_s16(b2, k[4]));
			const int16x8_t pr = vaddq_s16(vqrdmulhq_n_s16(r2, k[5]), vqrdmulhq_n_s16(b2, k[6]));
			vst1_u8(cb + x / 2, vqmovun_s16(vaddq_s16(pb, vdupq_n_s16(128))));
			vst1_u8(cr + x / 2, vqmovun_s16(vaddq_s16(pr, vdupq_n_s16(128))));
		}
		cp = c;
		c = cn;
		vp = v;
		v = vn;
	}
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

static inline const uint8_t *
ispn_line(const struct ispn_job *j, struct ispn_scratch *t, int32_t r, struct ispn_stats *st)
{
	r = r < 0 ? 1 : r >= (int32_t)j->rh ? (int32_t)j->rh - 2 : r;        /* outside: the line of the same colours */
	const uint32_t k = (uint32_t)r % 3;
	if (t->ur[k] != (uint32_t)r) {
		const bool odd = (r & 1) != 0, gfirst = j->front ? odd : !odd, stat = (r & 3) == 0;
		ispn_code(j, t->u[k] + ISPN_PAD, j->raw + (uint64_t)(uint32_t)r * j->rs, gfirst, gfirst ? 0 : 2, stat ? &st->gsum : NULL);
		st->gn += stat ? j->rw / 2 : 0;
		t->ur[k] = (uint32_t)r;
	}
	return t->u[k] + ISPN_PAD;
}

static inline void
ispn_unpack(uint16_t *d, const uint8_t *s, uint32_t n)
{
	const struct ispn_unp un = ispn_unp_init();
	uint32_t x = 0;
	for (; x + 16 <= n; x += 8, s += 10) {
		vst1q_u16(d + x, ispn_unp8(s, &un));
	}
	for (; x < n; x += 4, s += 5) {
		for (uint32_t k = 0; k < 4; k++) {
			d[x + k] = (uint16_t)(s[k] << 2 | ((s[4] >> (2 * k)) & 3));
		}
	}
}

/* raw line r converted and scaled to the output's width: luma into slot r % 2, chroma (if asked) into slot r % 3 */
static inline void
ispn_make(const struct ispn_job *j, struct ispn_scratch *t, uint32_t r, bool chroma, struct ispn_stats *st)
{
	const bool needy = t->yr[r % 2] != r, needc = chroma && t->cr_r[r % 3] != r;
	if (!needy && !needc) {
		return;
	}
	const uint8_t *u1 = ispn_line(j, t, (int32_t)r, st), *u0 = ispn_line(j, t, (int32_t)r - 1, st);
	const uint8_t *u2 = ispn_line(j, t, (int32_t)r + 1, st);
	uint8_t *y = t->y + ISPN_PAD, *cb = t->cb + ISPN_PAD, *cr = t->cr + ISPN_PAD;
	const bool odd = (r & 1) != 0;
	/* main GRBG: even G R, odd B G; front BGGR: even B G, odd G R */
	ispn_row(j, u0, u1, u2, j->front ? odd : !odd, j->front ? odd : !odd, y, needc ? cb : NULL, cr);
	if (needy) {
		if ((r & 15) == 0 && r + 1 < j->rh) {
			ispn_unpack(t->aw[0], j->raw + (uint64_t)r * j->rs, j->rw);
			ispn_unpack(t->aw[1], j->raw + (uint64_t)(r + 1) * j->rs, j->rw);
			ispn_awb(j, t->aw[0], t->aw[1], st);
		}
		uint8_t *d = t->hy[r % 2];
		const uint32_t n8 = j->W / 8;   /* (in a register: the stores could be j's, as far as the compiler knows) */
		const struct ispn_h8 *ht = j->hy;
		for (uint32_t i = 0; i < n8; i++) {
			vst1_u8(d + 8 * i, ispn_h8(y, &ht[i]));
		}
		t->yr[r % 2] = r;
	}
	if (needc) {
		uint8_t *d = t->hc[r % 3];
		const uint32_t n16 = j->W / 16;
		const struct ispn_h8 *ht = j->hc;
		for (uint32_t i = 0; i < n16; i++) {
			uint8x8x2_t v;
			v.val[0] = ispn_h8(cb, &ht[i]);
			v.val[1] = ispn_h8(cr, &ht[i]);
			vst2_u8(d + 16 * i, v);
		}
		t->cr_r[r % 3] = r;
	}
}

/*
 * lavender (mk_ispcnr.py): less colour noise: the eye takes little detail in colour, and dark scenes have a lot of noise
 * there. Down the rows a running value moves a quarter of the way to each sample, along the row a sample moves to
 * the mean of itself and its four neighbours on each side; in both a difference counts up to the limit only, so a colour
 * edge stronger than the noise stays. c: n bytes of Cb Cr pairs; out: NULL, only the running value.
 */
static inline void
ispn_cnr(const struct ispn_job *j, struct ispn_scratch *t, const uint8_t *c, bool out)
{
	const uint32_t n = j->W;
	const int16x8_t top = vreinterpretq_s16_s32(vdupq_n_s32((int32_t)((uint32_t)(uint16_t)(j->nr[0] * 16) | (uint32_t)j->nr[1] << 20)));
	const int16x8_t low = vnegq_s16(top);
	uint8_t *u = t->nc + ISPN_PAD;
	for (uint32_t x = 0; x < n; x += 16) {
		const uint8x16_t v = vld1q_u8(c + x);
		const int16x8_t a = vreinterpretq_s16_u16(vshll_n_u8(vget_low_u8(v), 4)), b = vreinterpretq_s16_u16(vshll_n_u8(vget_high_u8(v), 4));
		int16x8_t fa = a, fb = b;
		if (t->nset) {
			const int16x8_t da = vminq_s16(vmaxq_s16(vsubq_s16(vld1q_s16(t->nf + x), a), low), top);
			const int16x8_t db = vminq_s16(vmaxq_s16(vsubq_s16(vld1q_s16(t->nf + x + 8), b), low), top);
			fa = vaddq_s16(a, vsubq_s16(da, vshrq_n_s16(da, 2)));
			fb = vaddq_s16(b, vsubq_s16(db, vshrq_n_s16(db, 2)));
		}
		vst1q_s16(t->nf + x, fa);
		vst1q_s16(t->nf + x + 8, fb);
		if (out) {
			vst1q_u8(u + x, vqrshrun_high_n_s16(vqrshrun_n_s16(fa, 4), fb, 4));
		}
	}
	t->nset = true;
	if (!out) {
		return;
	}
	for (uint32_t k = 0; k < 8; k++) {              /* the end pairs again outside */
		u[(int)k - 8] = u[k & 1];
		u[n + k] = u[n - 2 + (k & 1)];
	}
	const int8x16_t hi = vreinterpretq_s8_s16(vdupq_n_s16((int16_t)(j->nr[0] | j->nr[1] << 8))), lo = vnegq_s8(hi);
	const uint8x16_t mid = vdupq_n_u8(128);
	for (uint32_t x = 0; x < n; x += 16) {
		const uint8x16_t v = vld1q_u8(u + x);
		const int8x16_t s = vreinterpretq_s8_u8(veorq_u8(v, mid));
		int16x8_t a = vdupq_n_s16(0), b = a;
		/* the four neighbours of the same kind on each side, written out (a loop with k != 0 stayed a loop) */
#define ISPN_CNR_K(k) do { \
			const int8x16_t q = vreinterpretq_s8_u8(veorq_u8(vld1q_u8(u + x + (k)), mid)); \
			const int8x16_t d = vminq_s8(vmaxq_s8(vqsubq_s8(q, s), lo), hi); \
			a = vaddw_s8(a, vget_low_s8(d)); \
			b = vaddw_high_s8(b, d); \
		} while (0)
		ISPN_CNR_K(-8);
		ISPN_CNR_K(-6);
		ISPN_CNR_K(-4);
		ISPN_CNR_K(-2);
		ISPN_CNR_K(2);
		ISPN_CNR_K(4);
		ISPN_CNR_K(6);
		ISPN_CNR_K(8);
#undef ISPN_CNR_K
		a = vaddq_s16(vqrdmulhq_n_s16(a, 3641), vreinterpretq_s16_u16(vmovl_u8(vget_low_u8(v))));         /* a ninth */
		b = vaddq_s16(vqrdmulhq_n_s16(b, 3641), vreinterpretq_s16_u16(vmovl_high_u8(v)));
		vst1q_u8(t->no + x, vqmovun_high_s16(vqmovun_s16(a), b));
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

/* the raw line of the chroma of output rows y, y + 1: the one nearest the middle */
static inline uint32_t
ispn_cline(const struct ispn_job *j, uint32_t y)
{
	const uint32_t r = (ispn_vpos(j, 2 * y + 2) + 64) >> 7;
	return r >= j->rh ? j->rh - 1 : r;
}

#define ISPN_WARM 16                    /* rows before a band's first that the colour filter starts with */

/* output rows y0 .. y1 (y0 even) */
static void
ispn_band(const struct ispn_job *j, struct ispn_scratch *t, uint32_t y0, uint32_t y1, struct ispn_stats *st, ispn_out out, void *ctx)
{
	memset(st, 0, sizeof(*st));
	memset(t->ur, 0xff, sizeof(t->ur));
	memset(t->yr, 0xff, sizeof(t->yr));
	memset(t->cr_r, 0xff, sizeof(t->cr_r));
	const bool nr = j->nr[0] > 0 && j->nr[1] > 0;
	t->nset = false;
	for (uint32_t y = y0 > ISPN_WARM ? y0 - ISPN_WARM : 0; nr && y < y0; y += 2) {
		struct ispn_stats none;
		memset(&none, 0, sizeof(none));
		const uint32_t rc = ispn_cline(j, y);
		ispn_make(j, t, rc, true, &none);
		ispn_cnr(j, t, t->hc[rc % 3], false);
	}
	for (uint32_t y = y0; y < y1; y++) {
		const uint32_t p = ispn_vpos(j, 2 * y + 1), ra = p >> 7, w = p & 127;
		const uint8_t *co = NULL;
		uint32_t rc = ~0u;
		if ((y & 1) == 0) {                     /* chroma: the line nearest the middle of rows y, y + 1 */
			rc = ispn_cline(j, y);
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
			if (nr) {
				ispn_cnr(j, t, co, true);
				co = t->no;
			}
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
