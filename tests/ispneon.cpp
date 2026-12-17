/*
 * lavender: the NEON camera conversion (xnu/src/LavenderIspNeon.h) against a plain scalar model of the same
 * arithmetic, on random and smooth raw frames. Run natively on arm64 (.github/workflows/neontest.yml).
 */
#include <stdio.h>
#include <stdlib.h>
#include <math.h>
#include <time.h>
#include "../xnu/src/LavenderIspNeon.h"

static struct ispn_job J;
static struct ispn_scratch T;
static uint8_t *outY, *outC, *refY, *refC, *raw;
static uint16_t *v;

static void
put(void *, uint32_t y, const uint8_t *yo, const uint8_t *co)
{
	memcpy(outY + (size_t)y * J.W, yo, J.W);
	if (co != NULL) {
		memcpy(outC + (size_t)(y / 2) * J.W, co, J.W);
	}
}

static int gamma10(int o)
{
	o = o > 1023 ? 1023 : o;
	if (o < 64) {
		return J.glow[o];
	}
	return J.gbase[o >> 4] + ((J.gstep[o >> 4] * (o & 15) + 8) >> 4);
}

/* the sample at (r, x) with its colour's gain, gamma-coded */
static int coded(int r, int x)
{
	const int H = (int)J.rh, W = (int)J.rw;
	r = r < 0 ? 1 : r >= H ? H - 2 : r;
	x = x < 0 ? 1 : x >= W ? W - 2 : x;
	const bool odd = r & 1, gfirst = J.front ? odd : !odd;
	const int c = ((x & 1) == 0) == gfirst ? 1 : gfirst ? 0 : 2;
	const int b = v[r * W + x] > 64 ? v[r * W + x] - 64 : 0;
	int64_t q = ((int64_t)(b * 32) * J.gm[c] * 2) >> 16;
	q <<= J.gk[c];
	return gamma10((int)(q > 32767 ? 32767 : q));
}

static uint8_t *cod;
static int at(int r, int x) { return cod[(r + 1) * ((int)J.rw + 2) + x + 1]; }
static int avg(int a, int b) { return (a + b + 1) >> 1; }

static void rgb(int r, int x, int *o)
{
	const bool gfirst = J.front ? r & 1 : !(r & 1), xr = gfirst;
	const int C = at(r, x), h = avg(at(r, x - 1), at(r, x + 1)), V = avg(at(r - 1, x), at(r + 1, x));
	const int d = avg(avg(at(r - 1, x - 1), at(r + 1, x - 1)), avg(at(r - 1, x + 1), at(r + 1, x + 1)));
	const bool green = ((x & 1) == 0) == gfirst;
	const int G = green ? C : (h + V) >> 1, X = green ? h : C, O = green ? V : d;
	o[0] = xr ? X : O;
	o[1] = G;
	o[2] = xr ? O : X;
}

static int clamp8(int a) { return a < 0 ? 0 : a > 255 ? 255 : a; }

static int hpos(int i, int n, int x0, int used, int last, int *w)
{
	int64_t p = ((int64_t)(2 * i + 1) * used * 64) / n - 64 + (int64_t)x0 * 128;
	p = p < 0 ? 0 : p > (int64_t)last * 128 ? (int64_t)last * 128 : p;
	*w = (int)(p & 127);
	return (int)(p >> 7);
}

static void model(void)
{
	const int W = (int)J.W, H = (int)J.H, rw = (int)J.rw, rh = (int)J.rh;
	uint8_t *fy = (uint8_t *)malloc((size_t)rw * rh), *fb = (uint8_t *)malloc((size_t)rw * rh), *fr = (uint8_t *)malloc((size_t)rw * rh);
	cod = (uint8_t *)malloc((size_t)(rw + 2) * (rh + 2));
	for (int r = -1; r <= rh; r++) {
		for (int x = -1; x <= rw; x++) {
			cod[(r + 1) * (rw + 2) + x + 1] = (uint8_t)coded(r, x);
		}
	}
	for (int r = 0; r < rh; r++) {
		for (int x = 0; x < rw; x += 2) {
			int a[3], b[3], m[3];
			rgb(r, x, a);
			rgb(r, x + 1, b);
			for (int k = 0; k < 3; k++) {
				m[k] = (a[k] + b[k] + 1) >> 1;
			}
			const int16_t *k = J.col;
			const int off = J.full ? 0 : 16;
			fy[r * rw + x] = (uint8_t)clamp8(off + clamp8((k[0] * a[0] + k[1] * a[1] + k[2] * a[2]) >> 7));
			fy[r * rw + x + 1] = (uint8_t)clamp8(off + clamp8((k[0] * b[0] + k[1] * b[1] + k[2] * b[2]) >> 7));
			const int dr = m[0] - m[1], db = m[2] - m[1];
			const int cb = ((dr * k[3] + 2048) >> 12) + ((db * k[4] + 2048) >> 12);
			const int cr = ((dr * k[5] + 2048) >> 12) + ((db * k[6] + 2048) >> 12);
			fb[r * rw + x / 2] = (uint8_t)clamp8(128 + cb);
			fr[r * rw + x / 2] = (uint8_t)clamp8(128 + cr);
		}
	}
	for (int y = 0; y < H; y++) {
		int wv, r = hpos(y, H, (int)J.ry0, (int)J.rhu, rh - 1, &wv);
		for (int i = 0; i < W; i++) {
			int w, x = hpos(i, W, (int)J.rx0, (int)J.rwu, rw - 1, &w);
			const uint8_t *p = fy + r * rw + x, *q = p + (wv ? rw : 0);
			const int a = (p[0] * (128 - w) + (w ? p[1] * w : 0) + 64) >> 7, b = (q[0] * (128 - w) + (w ? q[1] * w : 0) + 64) >> 7;
			refY[y * W + i] = (uint8_t)(wv ? (a * (128 - wv) + b * wv + 64) >> 7 : a);
		}
		if (y & 1) {
			continue;
		}
		int64_t p = ((int64_t)(2 * y + 2) * J.rhu * 64) / H - 64 + (int64_t)J.ry0 * 128;
		p = p < 0 ? 0 : p > (int64_t)(rh - 1) * 128 ? (int64_t)(rh - 1) * 128 : p;
		int rc = (int)((p + 64) >> 7);
		rc = rc >= rh ? rh - 1 : rc;
		for (int i = 0; i < W / 2; i++) {
			int w, x = hpos(i, W / 2, (int)J.rx0 / 2, (int)J.rwu / 2, rw / 2 - 1, &w);
			const uint8_t *b = fb + rc * rw + x, *c = fr + rc * rw + x;
			refC[y / 2 * W + 2 * i] = (uint8_t)((b[0] * (128 - w) + (w ? b[1] * w : 0) + 64) >> 7);
			refC[y / 2 * W + 2 * i + 1] = (uint8_t)((c[0] * (128 - w) + (w ? c[1] * w : 0) + 64) >> 7);
		}
	}
	free(cod);
	free(fy);
	free(fb);
	free(fr);
}

/* the colour noise filter on refC, band by band as ispn_band does it */
static void cnr(const uint32_t *cut, int bands)
{
	const int W = (int)J.W, rows = (int)J.H / 2;
	uint8_t *in = (uint8_t *)malloc((size_t)W * rows), *u = (uint8_t *)malloc(W);
	int *f = (int *)malloc(sizeof(int) * W);
	memcpy(in, refC, (size_t)W * rows);
	for (int b = 0; b < bands; b++) {
		const int q0 = (int)cut[b] / 2, q1 = (int)cut[b + 1] / 2, from = q0 > 8 ? q0 - 8 : 0;
		for (int q = from; q < q1; q++) {
			for (int x = 0; x < W; x++) {
				const int a = in[q * W + x] * 16, T = J.nr[x & 1] * 16;
				int d = q == from ? 0 : f[x] - a;
				d = d > T ? T : d < -T ? -T : d;
				f[x] = a + d - (d >> 2);
				u[x] = (uint8_t)clamp8((f[x] + 8) >> 4);
			}
			for (int x = 0; q >= q0 && x < W; x++) {
				const int T = J.nr[x & 1];
				int sum = 0;
				for (int k = -4; k <= 4; k++) {
					int i = x / 2 + k;
					i = i < 0 ? 0 : i >= W / 2 ? W / 2 - 1 : i;
					const int d = (int)u[2 * i + (x & 1)] - (int)u[x];
					sum += d > T ? T : d < -T ? -T : d;
				}
				refC[q * W + x] = (uint8_t)clamp8((int)u[x] + ((sum * 3641 * 2 + 32768) >> 16));
			}
		}
	}
	free(in);
	free(u);
	free(f);
}

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }

int
main(void)
{
	static const uint32_t g[][4] = { { 2000, 1500, 1920, 1080 }, { 2000, 1500, 1504, 1128 }, { 2000, 1500, 2304, 1296 },
		{ 2112, 1568, 1920, 1080 }, { 2000, 1500, 4032, 3024 }, { 2112, 1568, 1440, 1080 }, { 2000, 1500, 1280, 720 } };
	static const uint32_t gains[][3] = { { 65536, 65536, 65536 }, { 2400 * 420, 2400 * 256, 2400 * 600 }, { 900 * 300, 900 * 256, 900 * 500 },
		{ 65535 * 256, 4096 * 256, 8000 * 1200 } };
	/* 4096ths: none, a strong one (red takes off much green), one with red's luma weight below 0, one with blue's */
	static const int32_t mats[4][9] = { { 4096, 0, 0, 0, 4096, 0, 0, 0, 4096 }, { 8192, -4096, 0, -400, 5496, -1000, 600, -4504, 8000 },
		{ 5200, -800, -304, -1500, 5200, 396, -1200, -4400, 9696 }, { 8600, -4900, 396, -240, 5496, -1160, 700, -4900, 8296 } };
	int bad = 0, n = 0;
	/* without a matrix: grey stays grey, and the weights are BT.601's and BT.709's */
	for (int t = 0; t < 4; t++) {
		static const double kr[2] = { .299, .2126 }, kb[2] = { .114, .0722 };
		const bool full = t & 1, hd = t & 2;
		int16_t c[7];
		ispn_colour(mats[0], full, hd, c);
		const double s = full ? 1 : 219 / 255., q = full ? 1 : 224 / 255., r = kr[hd], b = kb[hd];
		const double want[7] = { 128 * s * r, 128 * s * (1 - r - b), 128 * s * b, -q * r / (2 - 2 * b) * 4096, q / 2 * 4096, q / 2 * 4096, -q * b / (2 - 2 * r) * 4096 };
		for (int i = 0; i < 7; i++) {
			if (fabs(c[i] - want[i]) > (i < 3 ? 1.1 : 4)) {
				printf("weight %d of %d: %d, not %.1f\n", i, t, c[i], want[i]);
				bad++;
			}
		}
	}
	raw = (uint8_t *)malloc(2640 * 1568);
	v = (uint16_t *)malloc(2112 * 1568 * 2);
	outY = (uint8_t *)malloc(4032 * 3024); outC = (uint8_t *)malloc(4032 * 1512);
	refY = (uint8_t *)malloc(4032 * 3024); refC = (uint8_t *)malloc(4032 * 1512);
	for (unsigned k = 0; k < sizeof(g) / sizeof(g[0]); k++) {
		const uint32_t rw = g[k][0], rh = g[k][1], W = g[k][2], H = g[k][3], rs = (rw * 5 / 4 + 7) & ~7u;
		for (int t = 0; t < 4; t++, n++) {
			for (uint32_t r = 0; r < rh; r++) {
				for (uint32_t x = 0; x < rw; x++) {
					int a = t & 1 ? rand() & 1023 : (int)(64 + (x * 700 / rw + r * 250 / rh) % 960 + (uint32_t)(rand() & 7));
					v[r * rw + x] = (uint16_t)(a > 1023 ? 1023 : a);
				}
				for (uint32_t x = 0; x < rw; x += 4) {
					uint8_t *p = raw + r * rs + x / 4 * 5;
					p[4] = 0;
					for (uint32_t q = 0; q < 4; q++) {
						p[q] = (uint8_t)(v[r * rw + x + q] >> 2);
						p[4] |= (uint8_t)((v[r * rw + x + q] & 3) << (2 * q));
					}
				}
			}
			J.raw = raw; J.rw = rw; J.rh = rh; J.rs = rs; J.W = W; J.H = H;
			J.rwu = rw; J.rhu = rh;
			if ((uint64_t)W * rh > (uint64_t)H * rw) {
				J.rhu = (uint32_t)((uint64_t)rw * H / W);
			} else if ((uint64_t)W * rh < (uint64_t)H * rw) {
				J.rwu = (uint32_t)((uint64_t)rh * W / H);
			}
			J.rx0 = ((rw - J.rwu) / 2) & ~1u; J.ry0 = ((rh - J.rhu) / 2) & ~1u;
			J.front = rw == 2112; J.full = t & 1;
			ispn_colour(mats[(t + k) % 4], t & 1, t & 2, J.col);
			memcpy(J.gain, gains[t], sizeof(J.gain));
			J.ax0 = W / 3; J.ax1 = 2 * W / 3; J.ay0 = H / 3; J.ay1 = 2 * H / 3; J.awr = 400; J.awb = 500;
			if (!ispn_can(rw, rh, J.rwu, J.rhu, W, H)) {
				printf("geometry %ux%u -> %ux%u not taken\n", rw, rh, W, H);
				bad++;
				continue;
			}
			static const int16_t nrs[4][2] = { { 0, 0 }, { 28, 17 }, { 5, 3 }, { 40, 24 } };
			memcpy(J.nr, nrs[(t + k / 2) % 4], sizeof(J.nr));
			ispn_prepare(&J);
			model();
			struct ispn_stats st;
			uint64_t ys = 0;
			const uint32_t cut[6] = { 0, (H / 5) & ~1u, (H * 2 / 5) & ~1u, (H / 2) & ~1u, (H * 4 / 5) & ~1u, H };
			if (J.nr[0] != 0) {
				cnr(cut, 5);
			}
			for (int b = 0; b < 5; b++) {
				ispn_band(&J, &T, cut[b], cut[b + 1], &st, put, NULL);
				ys += st.ysum;
			}
			size_t by = 0, bc = 0;
			uint64_t rys = 0;
			for (size_t i = 0; i < (size_t)W * H; i++) {
				by += outY[i] != refY[i];
				rys += J.full ? refY[i] : (uint64_t)(refY[i] - 16);
			}
			for (size_t i = 0; i < (size_t)W * H / 2; i++) {
				bc += outC[i] != refC[i];
			}
			rys = J.full ? rys : rys * 256 / 220;
			const bool sums = ys + 5 >= rys && ys <= rys + 5;
			if (by || bc || !sums) {
				printf("MISMATCH %ux%u -> %ux%u t %d: luma %zu chroma %zu, sum %llu want %llu\n", rw, rh, W, H, t, by, bc,
				    (unsigned long long)ys, (unsigned long long)rys);
				bad++;
			}
		}
		for (int on = 0; on < 2; on++) {
			J.nr[0] = J.nr[1] = (int16_t)(on ? 20 : 0);
			const double t0 = now();
			struct ispn_stats st;
			for (int i = 0; i < 20; i++) {
				ispn_band(&J, &T, 0, H, &st, put, NULL);
			}
			printf("ispneon: %ux%u -> %ux%u%s: %.2f ms a frame on one core\n", rw, rh, W, H, on ? ", colour noise filter" : "", (now() - t0) / 20);
		}
	}
	printf("ispneon: %d of %d frames differ\n", bad, n);
	return bad != 0;
}
