/*
 * lavender (mk_m2sneon.py): the M2S scaler's inner loops with NEON. Each returns how many samples it did from the
 * row's start; the scalar loop does the rest. Same bytes as the scalar loops.
 */
#ifndef LAVENDER_M2_NEON_H
#define LAVENDER_M2_NEON_H
#include <stdint.h>
#include <arm_neon.h>

/* 8-bit samples as 10-bit, three a 32-bit word, low bits first: whole groups of 24 (full range) or 12 */
static inline uint32_t
lv_neon_pack10(uint32_t *dst, const uint8_t *src, uint32_t n, bool full)
{
	uint32_t x = 0;
	if (!full) {                            /* a << 2 | b << 12 | c << 22: a and c as halves, b as a word */
		static const uint8_t iac[16] = { 0, 255, 2, 255, 3, 255, 5, 255, 6, 255, 8, 255, 9, 255, 11, 255 };
		static const uint8_t ib[16] = { 1, 255, 255, 255, 4, 255, 255, 255, 7, 255, 255, 255, 10, 255, 255, 255 };
		static const int16_t sh[8] = { 2, 6, 2, 6, 2, 6, 2, 6 };
		const uint8x16_t tac = vld1q_u8(iac), tb = vld1q_u8(ib);
		const int16x8_t vs = vld1q_s16(sh);
		for (; x + 16 <= n; x += 12, dst += 4) {        /* 16 bytes are read */
			const uint8x16_t v = vld1q_u8(src + x);
			const uint16x8_t ac = vshlq_u16(vreinterpretq_u16_u8(vqtbl1q_u8(v, tac)), vs);
			const uint32x4_t b = vshlq_n_u32(vreinterpretq_u32_u8(vqtbl1q_u8(v, tb)), 12);
			vst1q_u32(dst, vorrq_u32(vreinterpretq_u32_u16(ac), b));
		}
		return x;
	}
	for (; x + 24 <= n; x += 24, dst += 8) {
		const uint8x8x3_t v = vld3_u8(src + x);
		const uint16x8_t a = vorrq_u16(vshll_n_u8(v.val[0], 2), vmovl_u8(vshr_n_u8(v.val[0], 6)));
		const uint16x8_t b = vorrq_u16(vshll_n_u8(v.val[1], 2), vmovl_u8(vshr_n_u8(v.val[1], 6)));
		const uint16x8_t c = vorrq_u16(vshll_n_u8(v.val[2], 2), vmovl_u8(vshr_n_u8(v.val[2], 6)));
		const uint32x4_t lo = vorrq_u32(vorrq_u32(vmovl_u16(vget_low_u16(a)), vshll_n_u16(vget_low_u16(b), 10)),
		    vshlq_n_u32(vmovl_u16(vget_low_u16(c)), 20));
		const uint32x4_t hi = vorrq_u32(vorrq_u32(vmovl_u16(vget_high_u16(a)), vshll_n_u16(vget_high_u16(b), 10)),
		    vshlq_n_u32(vmovl_u16(vget_high_u16(c)), 20));
		vst1q_u32(dst, lo);
		vst1q_u32(dst + 4, hi);
	}
	return x;
}

/* sixteen luma samples plus d, held to lo..hi; where d is 0 the sample stays as it is (also outside lo..hi) */
static inline uint8x16_t
lv_neon_luma(uint8x16_t y, int8x16_t d, uint8x16_t lo, uint8x16_t hi)
{
	return vbslq_u8(vceqzq_s8(d), y, vminq_u8(vmaxq_u8(vsqaddq_u8(y, d), lo), hi));
}

/*
 * BT.709 -> P3 on two luma rows and their chroma row, in place: whole groups of 16 luma samples. All in 16 bits:
 * (3734 cb + 49 cr) >> 12 = cb + ((-362 cb + 49 cr) >> 12) = cb + ((-181 cb + (49 cr >> 1)) >> 11) and
 * (-46 cb + 3228 cr) >> 12 = cr + ((-46 cb - 868 cr) >> 12) = cr + ((-217 cr + (-46 cb >> 2)) >> 10), exactly (the
 * bits shifted out first are below the other term's lowest one).
 */
static inline uint32_t
lv_neon_p3(uint8_t *y0, uint8_t *y1, uint8_t *c, uint32_t w, int ka, int kb, int lo, int hi)
{
	const uint8x16_t vlo = vdupq_n_u8((uint8_t)lo), vhi = vdupq_n_u8((uint8_t)hi);
	const int16x8_t mid = vdupq_n_s16(128);
	uint32_t x = 0;
	for (; x + 16 <= w; x += 16) {
		const uint8x16_t v = vld1q_u8(c + x);           /* cb, cr, ... */
		const int16x8_t cb = vsubq_s16(vreinterpretq_s16_u16(vandq_u16(vreinterpretq_u16_u8(v), vdupq_n_u16(255))), mid);
		const int16x8_t cr = vsubq_s16(vreinterpretq_s16_u16(vshrq_n_u16(vreinterpretq_u16_u8(v), 8)), mid);
		/* |ka cb + kb cr| <= 128 x (64 + 119): 16 bits are enough; the result within -6 .. 5 */
		const int8x8_t dl = vmovn_s16(vshrq_n_s16(vmlaq_n_s16(vmulq_n_s16(cb, (int16_t)ka), cr, (int16_t)kb), 12));
		const int8x16_t d = vcombine_s8(vzip1_s8(dl, dl), vzip2_s8(dl, dl));
		vst1q_u8(y0 + x, lv_neon_luma(vld1q_u8(y0 + x), d, vlo, vhi));
		vst1q_u8(y1 + x, lv_neon_luma(vld1q_u8(y1 + x), d, vlo, vhi));
		const int16x8_t b = vsraq_n_s16(vaddq_s16(cb, mid), vmlaq_n_s16(vshrq_n_s16(vmulq_n_s16(cr, 49), 1), cb, -181), 11);
		const int16x8_t r = vsraq_n_s16(vaddq_s16(cr, mid), vmlaq_n_s16(vshrq_n_s16(vmulq_n_s16(cb, -46), 2), cr, -217), 10);
		const uint8x8_t ub = vqmovun_s16(b), ur = vqmovun_s16(r);
		vst1q_u8(c + x, vcombine_u8(vzip1_u8(ub, ur), vzip2_u8(ub, ur)));
	}
	return x;
}
#endif
