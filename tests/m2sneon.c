/*
 * lavender: the NEON loops of the M2S scaler (xnu/src/LavenderM2Neon.h) against the scalar ones they replace.
 * Run natively on arm64: .github/workflows/neontest.yml.   cc -O2 -o t tests/m2sneon.c && ./t
 */
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "../xnu/src/LavenderM2Neon.h"

static int clamp8(int v) { return v < 0 ? 0 : v > 255 ? 255 : v; }

__attribute__((noinline)) static void
pack_ref(uint32_t *dst, const uint8_t *src, uint32_t x, uint32_t n, bool full)
{
	for (; x + 2 < n; x += 3) {
		uint32_t a = src[x], b = src[x + 1], c = src[x + 2];
		*dst++ = full ? (a << 2 | a >> 6) | (b << 2 | b >> 6) << 10 | (c << 2 | c >> 6) << 20 : a << 2 | b << 12 | c << 22;
	}
	if (x < n) {
		uint32_t v = 0;
		for (uint32_t q = 0; x + q < n; q++) {
			uint32_t a = src[x + q];
			v |= (full ? (a << 2 | a >> 6) : a << 2) << (10 * q);
		}
		*dst = v;
	}
}

__attribute__((noinline)) static void
p3_ref(uint8_t *y0, uint8_t *y1, uint8_t *c, uint32_t cx, uint32_t w, int ka, int kb, int lo, int hi)
{
	for (; cx < w / 2; cx++) {
		int cb = (int)c[2 * cx] - 128, cr = (int)c[2 * cx + 1] - 128, dl = (ka * cb + kb * cr) >> 12;
		if (dl != 0) {
			for (uint32_t k = 0; k < 2; k++) {
				int a = y0[2 * cx + k] + dl, b = y1[2 * cx + k] + dl;
				y0[2 * cx + k] = (uint8_t)(a < lo ? lo : a > hi ? hi : a);
				y1[2 * cx + k] = (uint8_t)(b < lo ? lo : b > hi ? hi : b);
			}
		}
		c[2 * cx] = (uint8_t)clamp8(128 + ((3734 * cb + 49 * cr) >> 12));
		c[2 * cx + 1] = (uint8_t)clamp8(128 + ((-46 * cb + 3228 * cr) >> 12));
	}
}

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }

int
main(void)
{
	enum { W = 2048 };
	static uint8_t a[3][W], b[3][W];
	static uint32_t pa[W], pb[W];
	int bad = 0;
	/* every chroma pair with every luma value (both ranges); then random rows of every width */
	for (int full = 0; full < 2; full++) {
		const int ka = full ? -64 : -63, kb = full ? -119 : -116, lo = full ? 0 : 16, hi = full ? 255 : 235;
		for (int t = 0; t < 65536 * 2 + 4000; t++) {
			uint32_t w = t < 131072 ? 16 : 2 + 2 * (uint32_t)(rand() % 600);
			for (uint32_t i = 0; i < w; i++) {
				a[0][i] = (uint8_t)(t < 131072 ? i * 8 + (t >> 16) * 128 + (t & 7) : rand());
				a[1][i] = (uint8_t)(t < 131072 ? i * 8 + (t >> 16) * 128 + ((t + 3) & 7) : rand());
				a[2][i] = (uint8_t)(t < 131072 ? (i & 1 ? t >> 8 : t) : rand());
			}
			memcpy(b, a, sizeof(a));
			p3_ref(a[0], a[1], a[2], 0, w, ka, kb, lo, hi);
			p3_ref(b[0], b[1], b[2], lv_neon_p3(b[0], b[1], b[2], w, ka, kb, lo, hi) / 2, w, ka, kb, lo, hi);
			bad += memcmp(a, b, sizeof(a)) != 0;
			memset(pa, 0, (w + 8) * 4);
			memset(pb, 0, (w + 8) * 4);
			pack_ref(pa, a[0], 0, w, full);
			uint32_t x = lv_neon_pack10(pb, a[0], w, full);
			pack_ref(pb + x / 3, a[0], x, w, full);
			bad += memcmp(pa, pb, (w + 8) * 4) != 0;
		}
	}
	double t0 = now();
	for (int k = 0; k < 9600; k++) {
		p3_ref(a[0], a[1], a[2], 0, 1080, -63, -116, 16, 235);
		for (int r = 0; r < 3; r++) {
			pack_ref(pa, a[r], 0, 1080, false);
		}
	}
	double t1 = now();
	for (int k = 0; k < 9600; k++) {
		p3_ref(b[0], b[1], b[2], lv_neon_p3(b[0], b[1], b[2], 1080, -63, -116, 16, 235) / 2, 1080, -63, -116, 16, 235);
		for (int r = 0; r < 3; r++) {
			uint32_t x = lv_neon_pack10(pb, b[r], 1080, false);
			pack_ref(pb + x / 3, b[r], x, 1080, false);
		}
	}
	double t2 = now();
	printf("m2sneon: %d mismatches; a 1080x1920 frame: scalar %.2f ms, NEON %.2f ms\n", bad, (t1 - t0) / 10, (t2 - t1) / 10);
	return bad != 0;
}
