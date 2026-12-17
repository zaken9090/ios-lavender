/*
 * lavender: the NEON JPEG blocks (xnu/src/LavenderJpegNeon.h) against the kernel's scalar encoder, byte for byte.
 * tests/jpegcore.h is the encoder alone: python3 xnu/src/mk_jpeg.py --core tests/jpegcore.h. Native arm64.
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "../xnu/src/LavenderJpegNeon.h"
namespace scalar {
#include "jpegcore.h"
}

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }

static const uint8_t Q50[2][64] = {
	{ 16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
	  18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92, 49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99 },
	{ 17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99, 24, 26, 56, 99, 99, 99, 99, 99, 47, 66, 99, 99, 99, 99, 99, 99,
	  99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99 } };

int
main(void)
{
	const uint32_t W = 1504, H = 1120, B = 1536;
	uint8_t *y = (uint8_t *)malloc((size_t)B * H), *c = (uint8_t *)malloc((size_t)B * (H / 2));
	const uint32_t cap = 12u << 20;
	uint8_t *pa = (uint8_t *)malloc(cap), *pb = (uint8_t *)malloc(cap);
	int bad = 0;
	for (int pic = 0; pic < 6; pic++) {
		for (uint32_t i = 0; i < B * H; i++) {
			const uint32_t px = i % B, py = i / B;
			const double s = 128 + 90 * sin(px * 0.02) * cos(py * 0.013);
			y[i] = (uint8_t)(pic == 0 ? s : pic == 1 ? s + (rand() % 24) : pic == 2 ? rand() : pic == 3 ? ((px ^ py) & 1) * 255 :
			    pic == 4 ? ((px >> 3 ^ py >> 3) & 1) * 255 : 0);
			if (i < B * (H / 2)) {
				c[i] = (uint8_t)(pic == 2 ? rand() : pic == 3 ? ((px >> 1 ^ py) & 1) * 255 : pic == 5 ? 255 : 128 + 60 * sin(px * 0.01) + rand() % 6);
			}
		}
		for (int scale = 0; scale < 5; scale++) {
			static const int pc[5] = { 0, 10, 30, 100, 255 };       /* percent of the quality-50 tables */
			uint8_t q[2][64];
			for (int t = 0; t < 2; t++) {
				for (int i = 0; i < 64; i++) {
					const int v = (Q50[t][i] * pc[scale] + 50) / 100;
					q[t][i] = (uint8_t)(v < 1 ? 1 : v > 255 ? 255 : v);
				}
			}
			scalar::lvj_qr rl, rc;
			scalar::lvj_qr_make(&rl, q[0]);
			scalar::lvj_qr_make(&rc, q[1]);
			const struct lvj_ntab tl = { scalar::lvj_dcl_code, scalar::lvj_acl_code, scalar::lvj_dcl_size, scalar::lvj_acl_size, rl.r };
			const struct lvj_ntab tc = { scalar::lvj_dcc_code, scalar::lvj_acc_code, scalar::lvj_dcc_size, scalar::lvj_acc_size, rc.r };
			scalar::lvj_out a = { pa, 0, cap, 0, 0, 0 };
			struct lvj_out b = { pb, 0, cap, 0, 0, 0 };
			int32_t da[3] = { 0, 0, 0 }, db[3] = { 0, 0, 0 };
			const double t0 = now();
			for (uint32_t my = 0; my < H; my += 16) {
				for (uint32_t mx = 0; mx < W; mx += 16) {
					uint8_t blk[64];
					int16_t co[64];
					for (int k = 0; k < 4; k++) {
						for (int j = 0; j < 8; j++) {
							memcpy(blk + 8 * j, y + (size_t)(my + (k >> 1) * 8 + j) * B + mx + (k & 1) * 8, 8);
						}
						scalar::lvj_fdct(blk, &rl, co);
						scalar::lvj_block(&a, co, &da[0], 0);
					}
					for (int ch = 0; ch < 2; ch++) {
						for (int j = 0; j < 8; j++) {
							for (int i = 0; i < 8; i++) {
								blk[8 * j + i] = c[(size_t)(my / 2 + j) * B + mx + 2 * i + ch];
							}
						}
						scalar::lvj_fdct(blk, &rc, co);
						scalar::lvj_block(&a, co, &da[1 + ch], 1);
					}
				}
			}
			scalar::lvj_drain(&a);
			const double t1 = now();
			uint32_t got = 0;
			for (uint32_t my = 0; my < H; my += 16) {
				got += jpgn_row(&b, y + (size_t)my * B, B, c + (size_t)(my / 2) * B, B, W / 16, &tl, &tc, db);
			}
			const double t2 = now();
			scalar::lvj_drain((scalar::lvj_out *)&b);
			const bool ok = got == W / 16 * (H / 16) && a.n == b.n && a.bits == b.bits && a.acc == b.acc && memcmp(pa, pb, a.n) == 0;
			bad += !ok;
			printf("jpeg neon: picture %d tables %3d %%: %7u bytes, scalar %5.1f ms, neon %5.1f ms%s\n", pic, pc[scale], a.n, t1 - t0, t2 - t1,
			    ok ? "" : "  MISMATCH");
		}
	}
	/* too little room: stops between two MCUs, never past the end */
	{
		scalar::lvj_qr rl;
		scalar::lvj_qr_make(&rl, Q50[0]);
		const struct lvj_ntab tl = { scalar::lvj_dcl_code, scalar::lvj_acl_code, scalar::lvj_dcl_size, scalar::lvj_acl_size, rl.r };
		uint8_t *small = (uint8_t *)malloc(5000);
		struct lvj_out b = { small, 0, 5000, 0, 0, 0 };
		int32_t d[3] = { 0, 0, 0 };
		const uint32_t n = jpgn_row(&b, y, B, c, B, W / 16, &tl, &tl, d);
		if (b.n > 5000 || n == 0) {
			printf("jpeg neon: room MISMATCH\n");
			bad++;
		}
		free(small);
	}
	free(y); free(c); free(pa); free(pb);
	return bad != 0;
}
