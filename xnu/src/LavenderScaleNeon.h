/*
 * lavender (mk_m2szoom.py): the M2 scaler's zoomed quarter turn with NEON: 4:2:0 -> 4:2:0 of the same range, bilinear in
 * luma and chroma. A source row is scaled with table lookups, two of them blended, and the rows turned in blocks of
 * 16x16 bytes (8x8 chroma pairs). No kernel headers here (LavenderNeon.cpp, tests/scaleneon.cpp).
 */
#ifndef LAVENDER_SCALE_NEON_H
#define LAVENDER_SCALE_NEON_H
#include <stdint.h>
#include <arm_neon.h>

#define SCN_SEG 128                     /* destination rows (scaled samples of a source row) done at a time */

struct scn_job {
	const uint8_t *sy, *sc;                 /* source planes, their line bytes and the luma size */
	uint32_t sybpr, scbpr, sw, sh;
	uint8_t *dy, *dc;                       /* the destination rectangle's planes */
	uint32_t dybpr, dcbpr, dw, dh;
	uint32_t x0, y0, stepx, stepy;          /* 16.16: the source rectangle's corner, source samples a destination one */
	bool urev, vrev;                        /* destination rows go against the source's x / columns against its y */
};

struct scn_h8 {                         /* eight output bytes: the source byte at base, left / right from it, weights / 128 */
	uint32_t base;
	uint8_t l[8], r[8], wl[8], wr[8];
};

/* can this code do it? (eight outputs within 16 source bytes: a step of at most 1.8) */
static inline bool
scn_can(const struct scn_job *j)
{
	return j->stepx <= 117964 && j->stepy <= (8u << 16) && ((j->dw | j->dh | j->sw | j->sh) & 1) == 0 && j->dw >= 16 &&
	       j->dh >= 16 && j->sw >= 32 && j->sh >= 4 && j->sw <= 16384 && j->sh <= 16384;
}

/* output sample u of a plane (0 luma, 1 chroma): the source sample before it and the next one's weight / 128 */
static inline uint32_t
scn_pos(uint32_t c0, uint32_t step, uint32_t u, int chroma, uint32_t n, uint32_t *w)
{
	int64_t p = chroma ? ((int64_t)c0 + (int64_t)(2 * u + 1) * step) / 2 - 0x8000 : (int64_t)c0 + (int64_t)u * step + step / 2 - 0x8000;
	const int64_t last = (int64_t)(n - 1) << 16;
	p = p < 0 ? 0 : p > last ? last : p;
	*w = (uint32_t)(p >> 9) & 127;
	return (uint32_t)(p >> 16);
}

/* n output bytes from output sample u0 on; chroma: pairs (two bytes an output sample) */
static void
scn_table(struct scn_h8 *t, const struct scn_job *j, uint32_t u0, uint32_t n, int chroma)
{
	const uint32_t samples = chroma ? j->sw / 2 : j->sw, bytes = j->sw;
	for (uint32_t i = 0; i < n; i += 8, t++) {
		uint32_t l[8], w[8];
		for (uint32_t k = 0; k < 8; k++) {
			if (chroma) {
				l[k] = 2 * scn_pos(j->x0, j->stepx, u0 + (i + k) / 2, 1, samples, &w[k]) + (k & 1);
			} else {
				l[k] = scn_pos(j->x0, j->stepx, u0 + i + k, 0, samples, &w[k]);
			}
		}
		t->base = l[0] + 16 > bytes ? bytes - 16 : l[0];
		for (uint32_t k = 0; k < 8; k++) {
			t->l[k] = (uint8_t)(l[k] - t->base);
			t->r[k] = (uint8_t)(l[k] - t->base + (w[k] != 0 ? 1u + (uint32_t)chroma : 0));
			t->wl[k] = (uint8_t)(128 - w[k]);
			t->wr[k] = (uint8_t)w[k];
		}
	}
}

static inline void
scn_hrow(uint8_t *d, const uint8_t *s, const struct scn_h8 *t, uint32_t n)
{
	for (uint32_t i = 0; i < n; i += 8, t++) {
		const uint8x16_t v = vld1q_u8(s + t->base);
		const uint16x8_t p = vmlal_u8(vmull_u8(vqtbl1_u8(v, vld1_u8(t->l)), vld1_u8(t->wl)), vqtbl1_u8(v, vld1_u8(t->r)),
		    vld1_u8(t->wr));
		vst1_u8(d + i, vrshrn_n_u16(p, 7));
	}
}

/* two source rows (scaled, kept in h[], tags at[]) blended to output row v: n bytes (a multiple of 16) */
static inline void
scn_row(uint8_t *d, const struct scn_job *j, uint32_t v, int chroma, const struct scn_h8 *t, uint32_t n, uint8_t h[2][SCN_SEG + 16],
    uint32_t at[2])
{
	const uint8_t *s = chroma ? j->sc : j->sy;
	const uint32_t bpr = chroma ? j->scbpr : j->sybpr;
	uint32_t w;
	const uint32_t y = scn_pos(j->y0, j->stepy, v, chroma, chroma ? j->sh / 2 : j->sh, &w);
	for (uint32_t k = 0; k < (w != 0 ? 2u : 1u); k++) {
		if (at[(y + k) & 1] != y + k) {
			scn_hrow(h[(y + k) & 1], s + (uint64_t)(y + k) * bpr, t, n);
			at[(y + k) & 1] = y + k;
		}
	}
	const uint8_t *a = h[y & 1], *b = h[(y + 1) & 1];
	if (w == 0) {
		for (uint32_t i = 0; i < n; i += 16) {
			vst1q_u8(d + i, vld1q_u8(a + i));
		}
		return;
	}
	const uint8x8_t wa = vdup_n_u8((uint8_t)(128 - w)), wb = vdup_n_u8((uint8_t)w);
	for (uint32_t i = 0; i < n; i += 16) {
		const uint8x16_t p = vld1q_u8(a + i), q = vld1q_u8(b + i);
		const uint16x8_t lo = vmlal_u8(vmull_u8(vget_low_u8(p), wa), vget_low_u8(q), wb);
		const uint16x8_t hi = vmlal_u8(vmull_u8(vget_high_u8(p), wa), vget_high_u8(q), wb);
		vst1q_u8(d + i, vrshrn_high_n_u16(vrshrn_n_u16(lo, 7), hi, 7));
	}
}

/* 16 rows of 16 bytes (rows sbpr apart, sstep +1: r[0] first) -> 16 rows of the turned block, dstep apart */
static inline void
scn_turn16(uint8_t *d, int64_t dstep, const uint8_t *s, int64_t sstep)
{
	uint8x16_t a[16], b[16];
	for (int i = 0; i < 16; i++) {
		a[i] = vld1q_u8(s + i * sstep);
	}
	for (int r = 0; r < 4; r++) {           /* four perfect shuffles of the rows turn the block */
		for (int i = 0; i < 8; i++) {
			b[2 * i] = vzip1q_u8(a[i], a[i + 8]);
			b[2 * i + 1] = vzip2q_u8(a[i], a[i + 8]);
		}
		for (int i = 0; i < 16; i++) {
			a[i] = b[i];
		}
	}
	for (int i = 0; i < 16; i++) {
		vst1q_u8(d + i * dstep, a[i]);
	}
}

/* the same for 8x8 pairs */
static inline void
scn_turn8p(uint8_t *d, int64_t dstep, const uint8_t *s, int64_t sstep)
{
	uint16x8_t a[8], b[8];
	for (int i = 0; i < 8; i++) {
		a[i] = vreinterpretq_u16_u8(vld1q_u8(s + i * sstep));
	}
	for (int r = 0; r < 3; r++) {
		for (int i = 0; i < 4; i++) {
			b[2 * i] = vzip1q_u16(a[i], a[i + 4]);
			b[2 * i + 1] = vzip2q_u16(a[i], a[i + 4]);
		}
		for (int i = 0; i < 8; i++) {
			a[i] = b[i];
		}
	}
	for (int i = 0; i < 8; i++) {
		vst1q_u8(d + i * dstep, vreinterpretq_u8_u16(a[i]));
	}
}

/*
 * Destination rows jlo .. jhi (even; at least 16 of them). A block at an edge that is no multiple of the block size
 * overlaps its neighbour. nv: the columns (pairs) of a plane, blocks of bl of them.
 */
static void
scn_rows(const struct scn_job *j, uint32_t jlo, uint32_t jhi)
{
	uint8_t tmp[16][SCN_SEG], h[2][SCN_SEG + 16];
	struct scn_h8 t[SCN_SEG / 8];
	uint32_t at[2];

	for (uint32_t a = jlo, n; a < jhi; a += n) {
		n = jhi - a < SCN_SEG ? jhi - a : SCN_SEG;
		if (n < 16) {                           /* (the rest of a short last piece: with rows done already) */
			a = jhi - 16;
			n = 16;
		} else if ((n & 15) != 0) {
			n &= ~15u;
		}
		for (int c = 0; c < 2; c++) {
			const uint32_t bl = c ? 8 : 16, nv = c ? j->dw / 2 : j->dw, rows = c ? n / 2 : n, r0 = c ? a / 2 : a;
			const uint32_t all = c ? j->dh / 2 : j->dh, dbpr = c ? j->dcbpr : j->dybpr, px = c ? 2 : 1;
			const uint32_t u0 = j->urev ? all - r0 - rows : r0;     /* the first scaled sample of these rows */
			uint8_t *dst = (c ? j->dc : j->dy) + (uint64_t)(j->urev ? r0 + rows - 1 : r0) * dbpr;
			const int64_t ds = j->urev ? -(int64_t)dbpr : (int64_t)dbpr;
			scn_table(t, j, u0, rows * px, c);
			at[0] = at[1] = ~0u;
			for (uint32_t v = 0; v < nv; v += bl) {
				const uint32_t v0 = v + bl > nv ? nv - bl : v;
				for (uint32_t k = 0; k < bl; k++) {
					scn_row(tmp[j->vrev ? bl - 1 - k : k], j, v0 + k, c, t, rows * px, h, at);
				}
				uint8_t *col = dst + (j->vrev ? nv - bl - v0 : v0) * px;
				for (uint32_t r = 0; r < rows; r += bl) {
					if (c) {
						scn_turn8p(col + (int64_t)r * ds, ds, &tmp[0][2 * r], SCN_SEG);
					} else {
						scn_turn16(col + (int64_t)r * ds, ds, &tmp[0][r], SCN_SEG);
					}
				}
			}
		}
	}
}
#endif
