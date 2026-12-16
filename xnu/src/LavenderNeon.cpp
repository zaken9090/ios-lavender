/*
 * lavender (mk_m2sneon.py): the camera path's NEON loops, apart from the kernel's headers (their uint32x4_t is not
 * arm_neon.h's). Called a row at a time.
 */
#include "LavenderM2Neon.h"

extern "C" {
uint32_t lv_neon_row_pack10(uint32_t *dst, const uint8_t *src, uint32_t n, bool full);
uint32_t lv_neon_row_p3(uint8_t *y0, uint8_t *y1, uint8_t *c, uint32_t w, int ka, int kb, int lo, int hi);

uint32_t
lv_neon_row_pack10(uint32_t *dst, const uint8_t *src, uint32_t n, bool full)
{
	return lv_neon_pack10(dst, src, n, full);
}

uint32_t
lv_neon_row_p3(uint8_t *y0, uint8_t *y1, uint8_t *c, uint32_t w, int ka, int kb, int lo, int hi)
{
	return lv_neon_p3(y0, y1, c, w, ka, kb, lo, hi);
}
}
