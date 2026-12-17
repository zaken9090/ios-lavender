/*
 * lavender: the NEON quarter turn (xnu/src/LavenderTurnNeon.h) against a plain loop. Native arm64
 * (.github/workflows/neontest.yml).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "../xnu/src/LavenderTurnNeon.h"

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }

int
main(void)
{
	/* destination w h (samples), line bytes source and destination, offset of the source and of the destination, sample bytes */
	static const uint32_t g[][7] = { { 1080, 1920, 1920, 1088, 0, 0, 1 }, { 540, 960, 1920, 1088, 0, 0, 2 }, { 1080, 1920, 2304, 1088, 192, 0, 1 },
		{ 540, 960, 2304, 1088, 192, 0, 2 }, { 1128, 1504, 1536, 1152, 0, 0, 1 }, { 564, 752, 1536, 1152, 0, 0, 2 }, { 1126, 1502, 1503, 1127, 1, 3, 1 },
		{ 37, 53, 110, 80, 2, 5, 2 }, { 16, 16, 16, 16, 0, 0, 1 }, { 7, 100, 128, 7, 0, 0, 1 }, { 1080, 1920, 1920, 1080, 0, 0, 1 } };
	int bad = 0, n = 0;
	for (unsigned k = 0; k < sizeof(g) / sizeof(g[0]); k++) {
		const uint32_t w = g[k][0], h = g[k][1], sb = g[k][2], db = g[k][3], so = g[k][4], dof = g[k][5], px = g[k][6];
		/* exact sizes: the last row ends with its last sample */
		const size_t ss = so + (size_t)sb * (w - 1) + h * px, ds = dof + (size_t)db * (h - 1) + w * px;
		uint8_t *s = (uint8_t *)malloc(ss), *d, *e = (uint8_t *)malloc(ds);
		if (posix_memalign((void **)&d, 64, ds) != 0) {
			return 1;
		}
		for (size_t i = 0; i < ss; i++) {
			s[i] = (uint8_t)rand();
		}
		for (int f = 0; f < 4; f++, n++) {
			const struct trn_job j = { s + so, d + dof, sb, db, w, h, (f & 1) != 0, (f & 2) != 0 };
			memset(d, 0xa5, ds);
			memset(e, 0xa5, ds);
			double t0 = now();
			for (uint32_t r = 0; r < h; r++) {
				for (uint32_t i = 0; i < w; i++) {
					const uint32_t u = j.urev ? h - 1 - r : r, v = j.vrev ? w - 1 - i : i;
					memcpy(e + dof + (size_t)r * db + i * px, s + so + (size_t)v * sb + u * px, px);
				}
			}
			double t1 = now();
			trn_plane(&j, px);
			double t2 = now();
			if (memcmp(d, e, ds) != 0) {
				printf("turn %ux%u px %u flips %d: MISMATCH\n", w, h, px, f);
				bad++;
			} else if (f == 2 && w > 500) {
				printf("turn neon: %ux%u px %u: plain loop %.2f ms, NEON %.2f ms\n", w, h, px, t1 - t0, t2 - t1);
			}
		}
		free(s); free(d); free(e);
	}
	/* the range conversion: every value at every place of a block and in the tail */
	for (int chroma = 0; chroma < 2; chroma++) {
		for (int v = 0; v < 256; v++, n++) {
			uint8_t r[55];
			const int w = chroma ? 128 + (((v - 128) * 292) >> 8) : ((v - 16) * 298) >> 8;
			memset(r, v, sizeof(r));
			trn_full(r, 54, chroma != 0);
			for (int i = 0; i < 55; i++) {
				if (r[i] != (i < 54 ? (w < 0 ? 0 : w > 255 ? 255 : w) : v)) {
					printf("range %d chroma %d at %d: MISMATCH\n", v, chroma, i);
					bad++;
					break;
				}
			}
		}
	}
	printf("turn neon: %d cases, %d bad\n", n, bad);
	return bad != 0;
}
