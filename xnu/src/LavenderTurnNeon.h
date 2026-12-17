/*
 * lavender (mk_m2sturn.py): a quarter turn of a plane with NEON, every byte (or chroma pair) moved as it is, with or without
 * mirroring. Tiles of one cache line by 64 source rows, in blocks of 16x16 bytes (8x8 pairs); the next tile's source lines
 * are asked for in advance, whole destination lines are zeroed instead of being read from memory first.
 * No kernel headers here (LavenderNeon.cpp, tests/turnneon.cpp).
 */
#ifndef LAVENDER_TURN_NEON_H
#define LAVENDER_TURN_NEON_H
#include <stdint.h>
#include <string.h>
#include <arm_neon.h>

struct trn_job {
	const uint8_t *s;                       /* the source plane: h samples a row, w rows */
	uint8_t *d;                             /* the destination: w samples a row, h rows */
	uint32_t sbpr, dbpr, w, h;
	bool urev, vrev;                        /* destination rows go against the source's x / columns against its y */
};

static inline bool
trn_zva64(void)
{
	uint64_t z;
	__asm__ volatile ("mrs %0, dczid_el0" : "=r" (z));
	return (z & 0x1f) == 4;                 /* allowed, 64 bytes */
}

static inline const uint8_t *
trn_row(const struct trn_job *j, uint32_t i)
{
	return j->s + (uint64_t)(j->vrev ? j->w - 1 - i : i) * j->sbpr;
}

/* 16x16 bytes at destination column i, row r */
static inline void
trn_block8(const struct trn_job *j, uint32_t i, uint32_t r)
{
	const uint32_t c = j->urev ? j->h - 16 - r : r;
	uint8x16_t a[16], b[16];
	const uint8_t *p = trn_row(j, i) + c;
	const int64_t step = j->vrev ? -(int64_t)j->sbpr : (int64_t)j->sbpr;
	for (int k = 0; k < 16; k++, p += step) {
		a[k] = vld1q_u8(p);
	}
#pragma clang loop unroll(full)
	for (int n = 0; n < 2; n++) {
#pragma clang loop unroll(full)
		for (int k = 0; k < 8; k++) {
			b[2 * k] = vzip1q_u8(a[k], a[k + 8]);
			b[2 * k + 1] = vzip2q_u8(a[k], a[k + 8]);
		}
#pragma clang loop unroll(full)
		for (int k = 0; k < 8; k++) {
			a[2 * k] = vzip1q_u8(b[k], b[k + 8]);
			a[2 * k + 1] = vzip2q_u8(b[k], b[k + 8]);
		}
	}
	uint8_t *q = j->d + (uint64_t)(j->urev ? r + 15 : r) * j->dbpr + i;
	const int64_t qs = j->urev ? -(int64_t)j->dbpr : (int64_t)j->dbpr;
#pragma clang loop unroll(full)
	for (int k = 0; k < 16; k++, q += qs) {
		vst1q_u8(q, a[k]);
	}
}

/* 8x8 pairs */
static inline void
trn_block16(const struct trn_job *j, uint32_t i, uint32_t r)
{
	const uint32_t c = j->urev ? j->h - 8 - r : r;
	uint16x8_t a[8], b[8];
	const uint8_t *p = trn_row(j, i) + 2 * c;
	const int64_t step = j->vrev ? -(int64_t)j->sbpr : (int64_t)j->sbpr;
#pragma clang loop unroll(full)
	for (int k = 0; k < 8; k++, p += step) {
		a[k] = vreinterpretq_u16_u8(vld1q_u8(p));
	}
#pragma clang loop unroll(full)
	for (int n = 0; n < 3; n++) {
#pragma clang loop unroll(full)
		for (int k = 0; k < 4; k++) {
			b[2 * k] = vzip1q_u16(a[k], a[k + 4]);
			b[2 * k + 1] = vzip2q_u16(a[k], a[k + 4]);
		}
#pragma clang loop unroll(full)
		for (int k = 0; k < 8; k++) {
			a[k] = b[k];
		}
	}
	uint8_t *q = j->d + (uint64_t)(j->urev ? r + 7 : r) * j->dbpr + 2 * i;
	const int64_t qs = j->urev ? -(int64_t)j->dbpr : (int64_t)j->dbpr;
#pragma clang loop unroll(full)
	for (int k = 0; k < 8; k++, q += qs) {
		vst1q_u8(q, vreinterpretq_u8_u16(a[k]));
	}
}

static inline void
trn_scalar(const struct trn_job *j, uint32_t i0, uint32_t i1, uint32_t r0, uint32_t r1, uint32_t px)
{
	for (uint32_t i = i0; i < i1; i++) {
		const uint8_t *s = trn_row(j, i);
		for (uint32_t r = r0; r < r1; r++) {
			memcpy(j->d + (uint64_t)r * j->dbpr + i * px, s + (j->urev ? j->h - 1 - r : r) * px, px);
		}
	}
}

/* the whole plane; px: bytes a sample, 1 or 2 */
static void
trn_plane(const struct trn_job *j, uint32_t px)
{
	const uint32_t n = 16 / px, t = 64 / px;        /* samples a block, a tile */
	const uint32_t w = j->w & ~(n - 1), h = j->h & ~(n - 1);
	const bool zva = trn_zva64() && ((uintptr_t)j->d & 63) == 0 && (j->dbpr & 63) == 0;
	for (uint32_t tr = 0; tr < h; tr += t) {
		const uint32_t re = tr + t < h ? tr + t : h;
		/* the source bytes of this strip: their first and last line */
		const uint32_t c0 = (j->urev ? j->h - re : tr) * px, c1 = c0 + (re - tr) * px - 1;
		for (uint32_t ti = 0; ti < w; ti += t) {
			const uint32_t ie = ti + t < w ? ti + t : w;
			for (uint32_t i = ie; i < ie + t && i < w; i++) {
				const uint8_t *s = trn_row(j, i);
				__builtin_prefetch(s + c0, 0, 3);
				if ((((uintptr_t)s + c0) ^ ((uintptr_t)s + c1)) >> 6) {
					__builtin_prefetch(s + c1, 0, 3);
				}
			}
			if (zva && ie - ti == t) {
				for (uint32_t r = tr; r < re; r++) {
					__asm__ volatile ("dc zva, %0" : : "r" (j->d + (uint64_t)r * j->dbpr + ti * px) : "memory");
				}
			}
			for (uint32_t i = ti; i < ie; i += n) {
				for (uint32_t r = tr; r < re; r += n) {
					if (px == 1) {
						trn_block8(j, i, r);
					} else {
						trn_block16(j, i, r);
					}
				}
			}
		}
	}
	trn_scalar(j, w, j->w, 0, h, px);
	trn_scalar(j, 0, j->w, h, j->h, px);
}

/*
 * Video range to full range in place, a row of n bytes: luma ((y - 16) x 298) >> 8 = a + (a x 42 >> 8), chroma 128 +
 * ((c - 128) x 292 >> 8) = c + ((c - 128) x 36 >> 8), held to 0 .. 255 (the scalar loops' numbers).
 */
static inline void
trn_full(uint8_t *p, uint32_t n, bool chroma)
{
	uint32_t x = 0;
	const uint8x16_t k16 = vdupq_n_u8(16), k42 = vdupq_n_u8(42);
	const int16x8_t mid = vdupq_n_s16(128);
	for (; x + 16 <= n; x += 16) {
		const uint8x16_t v = vld1q_u8(p + x);
		if (!chroma) {
			const uint8x16_t a = vqsubq_u8(v, k16);
			const uint16x8_t l = vmull_u8(vget_low_u8(a), vget_low_u8(k42)), h = vmull_high_u8(a, k42);
			vst1q_u8(p + x, vqaddq_u8(a, vuzp2q_u8(vreinterpretq_u8_u16(l), vreinterpretq_u8_u16(h))));
		} else {
			const int16x8_t l = vreinterpretq_s16_u16(vmovl_u8(vget_low_u8(v))), h = vreinterpretq_s16_u16(vmovl_high_u8(v));
			const int16x8_t a = vsraq_n_s16(l, vmulq_n_s16(vsubq_s16(l, mid), 36), 8);
			const int16x8_t b = vsraq_n_s16(h, vmulq_n_s16(vsubq_s16(h, mid), 36), 8);
			vst1q_u8(p + x, vqmovun_high_s16(vqmovun_s16(a), b));
		}
	}
	for (; x < n; x++) {
		const int v = chroma ? 128 + ((((int)p[x] - 128) * 292) >> 8) : (((int)p[x] - 16) * 298) >> 8;
		p[x] = (uint8_t)(v < 0 ? 0 : v > 255 ? 255 : v);
	}
}
#endif
