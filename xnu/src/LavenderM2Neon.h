/*
 * lavender (mk_m2sneon.py): the M2S scaler's inner loops with NEON. Each returns how many samples it did from the
 * row's start; the scalar loop does the rest. Same bytes as the scalar loops.
 */
#ifndef LAVENDER_M2_NEON_H
#define LAVENDER_M2_NEON_H
#include <stdint.h>
#include <arm_neon.h>

/* 8-bit samples as 10-bit, three a 32-bit word, low bits first: whole groups of 24 */
static inline uint32_t
lv_neon_pack10(uint32_t *dst, const uint8_t *src, uint32_t n, bool full)
{
	uint32_t x = 0;
	for (; x + 24 <= n; x += 24, dst += 8) {
		const uint8x8x3_t v = vld3_u8(src + x);
		uint16x8_t a = vshll_n_u8(v.val[0], 2), b = vshll_n_u8(v.val[1], 2), c = vshll_n_u8(v.val[2], 2);
		if (full) {
			a = vorrq_u16(a, vmovl_u8(vshr_n_u8(v.val[0], 6)));
			b = vorrq_u16(b, vmovl_u8(vshr_n_u8(v.val[1], 6)));
			c = vorrq_u16(c, vmovl_u8(vshr_n_u8(v.val[2], 6)));
		}
		const uint32x4_t lo = vorrq_u32(vorrq_u32(vmovl_u16(vget_low_u16(a)), vshll_n_u16(vget_low_u16(b), 10)),
		    vshlq_n_u32(vmovl_u16(vget_low_u16(c)), 20));
		const uint32x4_t hi = vorrq_u32(vorrq_u32(vmovl_u16(vget_high_u16(a)), vshll_n_u16(vget_high_u16(b), 10)),
		    vshlq_n_u32(vmovl_u16(vget_high_u16(c)), 20));
		vst1q_u32(dst, lo);
		vst1q_u32(dst + 4, hi);
	}
	return x;
}

/* eight luma samples plus d, held to lo..hi; where d is 0 the sample stays as it is (also outside lo..hi) */
static inline uint8x8_t
lv_neon_luma(uint8x8_t y, int16x8_t d, int16x8_t lo, int16x8_t hi)
{
	const int16x8_t a = vreinterpretq_s16_u16(vmovl_u8(y));
	const int16x8_t r = vminq_s16(vmaxq_s16(vaddq_s16(a, d), lo), hi);
	return vqmovun_s16(vbslq_s16(vceqq_s16(d, vdupq_n_s16(0)), a, r));
}

static inline uint8x8_t
lv_neon_chroma(int16x8_t cb, int16x8_t cr, int16_t k0, int16_t k1)
{
	const int32x4_t l = vmlal_n_s16(vmull_n_s16(vget_low_s16(cb), k0), vget_low_s16(cr), k1);
	const int32x4_t h = vmlal_n_s16(vmull_n_s16(vget_high_s16(cb), k0), vget_high_s16(cr), k1);
	return vqmovun_s16(vaddq_s16(vcombine_s16(vshrn_n_s32(l, 12), vshrn_n_s32(h, 12)), vdupq_n_s16(128)));
}

/* BT.709 -> P3 on two luma rows and their chroma row, in place: whole groups of 16 luma samples */
static inline uint32_t
lv_neon_p3(uint8_t *y0, uint8_t *y1, uint8_t *c, uint32_t w, int ka, int kb, int lo, int hi)
{
	const int16x8_t vlo = vdupq_n_s16((int16_t)lo), vhi = vdupq_n_s16((int16_t)hi);
	uint32_t x = 0;
	for (; x + 16 <= w; x += 16) {
		uint8x8x2_t v = vld2_u8(c + x);
		const int16x8_t cb = vreinterpretq_s16_u16(vsubl_u8(v.val[0], vdup_n_u8(128)));
		const int16x8_t cr = vreinterpretq_s16_u16(vsubl_u8(v.val[1], vdup_n_u8(128)));
		/* |ka cb + kb cr| <= 128 x (64 + 119): 16 bits are enough */
		const int16x8_t dl = vshrq_n_s16(vmlaq_n_s16(vmulq_n_s16(cb, (int16_t)ka), cr, (int16_t)kb), 12);
		const int16x8x2_t d = vzipq_s16(dl, dl);
		const uint8x16_t a = vld1q_u8(y0 + x), b = vld1q_u8(y1 + x);
		vst1q_u8(y0 + x, vcombine_u8(lv_neon_luma(vget_low_u8(a), d.val[0], vlo, vhi),
		    lv_neon_luma(vget_high_u8(a), d.val[1], vlo, vhi)));
		vst1q_u8(y1 + x, vcombine_u8(lv_neon_luma(vget_low_u8(b), d.val[0], vlo, vhi),
		    lv_neon_luma(vget_high_u8(b), d.val[1], vlo, vhi)));
		v.val[0] = lv_neon_chroma(cb, cr, 3734, 49);
		v.val[1] = lv_neon_chroma(cb, cr, -46, 3228);
		vst2_u8(c + x, v);
	}
	return x;
}
#endif
