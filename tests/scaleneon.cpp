/*
 * lavender: the NEON zoomed quarter turn (xnu/src/LavenderScaleNeon.h) against a plain scalar model of the same
 * arithmetic and, for luma, against the exact bilinear value. Native arm64 (.github/workflows/neontest.yml).
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "../xnu/src/LavenderScaleNeon.h"

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }

static int
mix(const uint8_t *p, uint32_t bpr, uint32_t x, uint32_t wx, uint32_t y, uint32_t wy, uint32_t px)
{
	const uint8_t *a = p + (size_t)y * bpr + x * px, *b = a + (wy ? bpr : 0);
	const uint32_t r = wx ? px : 0;
	const int u = (int)((a[0] * (128 - wx) + a[r] * wx + 64) >> 7), v = (int)((b[0] * (128 - wx) + b[r] * wx + 64) >> 7);
	return (int)((u * (int)(128 - wy) + v * (int)wy + 64) >> 7);
}

int
main(void)
{
	/* source w h, destination w h, zoom x 100 */
	static const uint32_t g[][5] = { { 1504, 1128, 1128, 1504, 116 }, { 1504, 1128, 1128, 1504, 300 }, { 2304, 1296, 1080, 1920, 100 },
		{ 2304, 1296, 1080, 1920, 150 }, { 1920, 1080, 1080, 1920, 233 }, { 1504, 1128, 1126, 1502, 127 }, { 1440, 1080, 1000, 1330, 100 } };
	int bad = 0, n = 0;
	for (unsigned k = 0; k < sizeof(g) / sizeof(g[0]); k++) {
		const uint32_t sw = g[k][0], sh = g[k][1], dw = g[k][2], dh = g[k][3], z = g[k][4];
		const uint32_t sb = (sw + 63) & ~63u, db = (dw + 63) & ~63u;
		/* exact sizes: a read past the end is an error under -fsanitize=address */
		uint8_t *sy = (uint8_t *)malloc((size_t)sb * sh), *sc = (uint8_t *)malloc((size_t)sb * (sh / 2));
		uint8_t *dy = (uint8_t *)malloc((size_t)db * dh), *dc = (uint8_t *)malloc((size_t)db * (dh / 2));
		for (uint32_t i = 0; i < sb * sh; i++) {
			sy[i] = (uint8_t)(k & 1 ? rand() : 128 + 100 * sin(i % sb * 0.05) * cos(i / sb * 0.03) + (rand() & 7));
		}
		for (uint32_t i = 0; i < sb * (sh / 2); i++) {
			sc[i] = (uint8_t)rand();
		}
		struct scn_job j;
		memset(&j, 0, sizeof(j));
		j.sy = sy; j.sc = sc; j.sybpr = j.scbpr = sb; j.sw = sw; j.sh = sh;
		j.dy = dy; j.dc = dc; j.dybpr = j.dcbpr = db; j.dw = dw; j.dh = dh;
		const uint32_t w16 = (uint32_t)(((uint64_t)sw << 16) * 100 / z), h16 = (uint32_t)(((uint64_t)sh << 16) * 100 / z);
		j.x0 = ((sw << 16) - w16) / 2; j.y0 = ((sh << 16) - h16) / 2;
		j.stepx = w16 / dh; j.stepy = h16 / dw;
		if (!scn_can(&j)) {
			printf("scale %ux%u -> %ux%u zoom %u: not taken\n", sw, sh, dw, dh, z);
			bad++;
			continue;
		}
		for (int f = 0; f < 4; f++, n++) {
			j.urev = f & 1; j.vrev = f & 2;
			memset(dy, 0, (size_t)db * dh);
			memset(dc, 0, (size_t)db * (dh / 2));
			const uint32_t cut[4] = { 0, (dh / 5) & ~63u, (dh * 3 / 5) & ~63u, dh };
			for (int b = 0; b < 3; b++) {
				scn_rows(&j, cut[b], cut[b + 1]);
			}
			size_t by = 0, bc = 0;
			int far = 0;
			for (uint32_t y = 0; y < dh; y++) {
				for (uint32_t x = 0; x < dw; x++) {
					uint32_t wx, wy;
					const uint32_t u = j.urev ? dh - 1 - y : y, v = j.vrev ? dw - 1 - x : x;
					const uint32_t px = scn_pos(j.x0, j.stepx, u, 0, sw, &wx), py = scn_pos(j.y0, j.stepy, v, 0, sh, &wy);
					const int got = dy[y * db + x];
					by += got != mix(sy, sb, px, wx, py, wy, 1);
					double X = (j.x0 + (u + 0.5) * j.stepx) / 65536 - 0.5, Y = (j.y0 + (v + 0.5) * j.stepy) / 65536 - 0.5;
					X = X < 0 ? 0 : X > sw - 1 ? sw - 1 : X;
					Y = Y < 0 ? 0 : Y > sh - 1 ? sh - 1 : Y;
					const uint32_t X0 = (uint32_t)X, Y0 = (uint32_t)Y, X1 = X0 + (X0 + 1 < sw), Y1 = Y0 + (Y0 + 1 < sh);
					const double e = (sy[Y0 * sb + X0] * (1 - X + X0) + sy[Y0 * sb + X1] * (X - X0)) * (1 - Y + Y0) +
					    (sy[Y1 * sb + X0] * (1 - X + X0) + sy[Y1 * sb + X1] * (X - X0)) * (Y - Y0);
					far += fabs(e - got) > 5;       /* (weights of 1/128 on random pictures: up to 4) */
				}
			}
			for (uint32_t y = 0; y < dh / 2; y++) {
				for (uint32_t x = 0; x < dw / 2; x++) {
					uint32_t wx, wy;
					const uint32_t u = j.urev ? dh / 2 - 1 - y : y, v = j.vrev ? dw / 2 - 1 - x : x;
					const uint32_t px = scn_pos(j.x0, j.stepx, u, 1, sw / 2, &wx), py = scn_pos(j.y0, j.stepy, v, 1, sh / 2, &wy);
					bc += dc[y * db + 2 * x] != mix(sc, sb, px, wx, py, wy, 2);
					bc += dc[y * db + 2 * x + 1] != mix(sc + 1, sb, px, wx, py, wy, 2);
				}
			}
			if (by || bc || far) {
				printf("MISMATCH %ux%u -> %ux%u zoom %u turn %d: luma %zu chroma %zu, far from bilinear %d\n", sw, sh, dw, dh, z, f, by, bc, far);
				bad++;
			}
		}
		const double t0 = now();
		for (int i = 0; i < 20; i++) {
			scn_rows(&j, 0, dh);
		}
		printf("scaleneon: %ux%u zoom %u -> %ux%u: %.2f ms a frame on one core\n", sw, sh, z, dw, dh, (now() - t0) / 20);
		free(sy); free(sc); free(dy); free(dc);
	}
	printf("scaleneon: %d of %d frames differ\n", bad, n);
	return bad != 0;
}
