"""lavender: M2S rotations of 4:2:0 pictures in 8x8 blocks (patch 1471).

Video recording ran at ~22 frames a second (encoder pts 33 and 66 ms apart, half and half) while the sensor gave 30:
each frame's preview went through M2S (the 2304x1296 ISP picture's 1920x1080 window rotated into a 1080x1920 '420v'
surface), 31-35 ms of work a frame for one byte at a time (runs mr1216a/b; lv_m2s_log=3000). m2s_move420 now moves
8x8 luma bytes and 4x4 chroma pairs a block: eight 64-bit loads, a transpose in registers when the rotation turns
rows into columns, eight 64-bit stores, in 64x64 tiles, the source rows of the block after next prefetched; edge blocks pixel by pixel as before. Same bytes for every
rotation and flip (host test against the old loop, all 8 orientations, odd sizes). Boot-arg lv_m2s_block=0: the
old loop.

usage: python mk_m2sblock.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


CORE = r'''/* lavender (mk_m2sblock.py): 8x8 bytes (luma) or 4x4 pairs (chroma) a block, 64-bit loads, transposed in registers */
static inline uint64_t
m2s_ld64(const uint8_t *p)
{
	uint64_t x;
	memcpy(&x, p, 8);
	return x;
}

static inline void
m2s_tr8(uint64_t *b)                    /* 8x8 bytes: b[r] byte c -> b[c] byte r */
{
	for (int r = 0; r < 4; r++) {
		uint64_t a = b[r], c = b[r + 4];
		b[r] = (a & 0xffffffffull) | (c << 32);
		b[r + 4] = (a >> 32) | (c & 0xffffffff00000000ull);
	}
	static const int p2[4] = { 0, 1, 4, 5 };
	for (int k = 0; k < 4; k++) {
		int r = p2[k];
		uint64_t a = b[r], c = b[r + 2], m = 0x0000ffff0000ffffull;
		b[r] = (a & m) | ((c & m) << 16);
		b[r + 2] = ((a >> 16) & m) | (c & ~m);
	}
	for (int r = 0; r < 8; r += 2) {
		uint64_t a = b[r], c = b[r + 1], m = 0x00ff00ff00ff00ffull;
		b[r] = (a & m) | ((c & m) << 8);
		b[r + 1] = ((a >> 8) & m) | (c & ~m);
	}
}

static inline void
m2s_tr4w(uint64_t *b)                   /* 4x4 16-bit pairs */
{
	for (int r = 0; r < 2; r++) {
		uint64_t a = b[r], c = b[r + 2];
		b[r] = (a & 0xffffffffull) | (c << 32);
		b[r + 2] = (a >> 32) | (c & 0xffffffff00000000ull);
	}
	for (int r = 0; r < 4; r += 2) {
		uint64_t a = b[r], c = b[r + 1], m = 0x0000ffff0000ffffull;
		b[r] = (a & m) | ((c & m) << 16);
		b[r + 1] = ((a >> 16) & m) | (c & ~m);
	}
}

static inline uint64_t
m2s_rev4w(uint64_t x)
{
	return (x >> 48) | ((x >> 16) & 0xffff0000ull) | ((x << 16) & 0xffff00000000ull) | (x << 48);
}

/* one plane: es 1 (bytes, 8x8 blocks) or 2 (pairs, 4x4 blocks); blocks at the edges pixel by pixel */
static void
m2s_move_plane(const uint8_t *src, uint32_t sbpr, uint8_t *dst, uint32_t dbpr, uint32_t w, uint32_t h, uint32_t es, int rot,
    uint32_t tf)
{
	const uint32_t B = es == 1 ? 8 : 4, T = 64 / es;  /* T x T tiles of blocks: the source lines stay in the cache */
	for (uint32_t mj = 0; mj < h; mj += T)
	for (uint32_t mi = 0; mi < w; mi += T)
	for (uint32_t tj = mj; tj < h && tj < mj + T; tj += B) {
		for (uint32_t ti = mi; ti < w && ti < mi + T; ti += B) {
			if (ti + B > w || tj + B > h) {
				for (uint32_t j = tj; j < h && j < tj + B; j++) {
					for (uint32_t i = ti; i < w && i < ti + B; i++) {
						uint32_t u, v;
						m2s_place(rot, tf, w, h, i, j, &u, &v);
						memcpy(dst + (uint64_t)j * dbpr + es * i, src + (uint64_t)v * sbpr + es * u, es);
					}
				}
				continue;
			}
			uint32_t u0, v0, u1, v1, u2, v2;
			m2s_place(rot, tf, w, h, ti, tj, &u0, &v0);
			m2s_place(rot, tf, w, h, ti + 1, tj, &u1, &v1);
			m2s_place(rot, tf, w, h, ti, tj + 1, &u2, &v2);
			int xu = (int)(u1 - u0), xv = (int)(v1 - v0), yu = (int)(u2 - u0), yv = (int)(v2 - v0);
			int64_t uf = (int64_t)u0 + (int64_t)(B - 1) * (xu + yu), vf = (int64_t)v0 + (int64_t)(B - 1) * (xv + yv);
			uint32_t umin = (uint32_t)(uf < (int64_t)u0 ? uf : u0), vmin = (uint32_t)(vf < (int64_t)v0 ? vf : v0);
			if (ti + 3 * B <= w) {          /* the source rows of the block after next, ahead of time */
				uint32_t pu0, pv0, pu1, pv1;
				m2s_place(rot, tf, w, h, ti + 2 * B, tj, &pu0, &pv0);
				m2s_place(rot, tf, w, h, ti + 3 * B - 1, tj + B - 1, &pu1, &pv1);
				uint32_t pu = pu0 < pu1 ? pu0 : pu1, pv = pv0 < pv1 ? pv0 : pv1;
				for (uint32_t r = 0; r < B; r++) {
					__builtin_prefetch(src + (uint64_t)(pv + r) * sbpr + es * pu);
				}
			}
			uint64_t b[8];
			for (uint32_t r = 0; r < B; r++) {
				b[r] = m2s_ld64(src + (uint64_t)(vmin + r) * sbpr + es * umin);
			}
			int rowstep, rowfirst;
			bool rev;
			if (xv != 0) {                  /* along a destination row the source goes down a column */
				if (es == 1) {
					m2s_tr8(b);
				} else {
					m2s_tr4w(b);
				}
				rowfirst = (int)(u0 - umin);
				rowstep = yu;
				rev = xv < 0;
			} else {
				rowfirst = (int)(v0 - vmin);
				rowstep = yv;
				rev = xu < 0;
			}
			for (uint32_t jj = 0; jj < B; jj++) {
				uint64_t x = b[rowfirst + rowstep * (int)jj];
				if (rev) {
					x = es == 1 ? __builtin_bswap64(x) : m2s_rev4w(x);
				}
				memcpy(dst + (uint64_t)(tj + jj) * dbpr + es * ti, &x, 8);
			}
		}
	}
}
'''

sub('''/* 4:2:0 to 4:2:0 of the same size and range: luma bytes and chroma pairs moved, in 32x32 tiles */
static void
m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox = 0, uint32_t oy = 0)
{
	const struct sweet_surface_plane *sy = &s->s->planes[0], *sc = &s->s->planes[1];
	const struct sweet_surface_plane *dyp = &d->s->planes[0], *dc = &d->s->planes[1];
	for (int pl = 0; pl < 2; pl++) {
		uint32_t w = pl ? d->w / 2 : d->w, h = pl ? d->h / 2 : d->h;
		uint32_t sbpr = pl ? sc->bytesPerRow : sy->bytesPerRow, dbpr = pl ? dc->bytesPerRow : dyp->bytesPerRow;
		const uint8_t *src = s->va + (pl ? sc->offset + (uint64_t)(oy / 2) * sbpr + ox : sy->offset + (uint64_t)oy * sbpr + ox);
		uint8_t *dst = d->va + (pl ? dc->offset : dyp->offset);
''', CORE + '''
static uint32_t s_m2s_block = 1;        /* lavender (mk_m2sblock.py): lv_m2s_block=0, the byte loop */

/* 4:2:0 to 4:2:0 of the same size and range: luma bytes and chroma pairs moved, in 32x32 tiles */
static void
m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox = 0, uint32_t oy = 0)
{
	const struct sweet_surface_plane *sy = &s->s->planes[0], *sc = &s->s->planes[1];
	const struct sweet_surface_plane *dyp = &d->s->planes[0], *dc = &d->s->planes[1];
	for (int pl = 0; pl < 2; pl++) {
		uint32_t w = pl ? d->w / 2 : d->w, h = pl ? d->h / 2 : d->h;
		uint32_t sbpr = pl ? sc->bytesPerRow : sy->bytesPerRow, dbpr = pl ? dc->bytesPerRow : dyp->bytesPerRow;
		const uint8_t *src = s->va + (pl ? sc->offset + (uint64_t)(oy / 2) * sbpr + ox : sy->offset + (uint64_t)oy * sbpr + ox);
		uint8_t *dst = d->va + (pl ? dc->offset : dyp->offset);
		if (s_m2s_block) {
			m2s_move_plane(src, sbpr, dst, dbpr, w, h, pl ? 2 : 1, rot, tf);
			continue;
		}
''')
sub('''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));''', '''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));
	PE_parse_boot_argn("lv_m2s_block", &s_m2s_block, sizeof(s_m2s_block));     /* (mk_m2sblock.py) */''')
open(path, 'w', newline='\n').write(s)
print('mk_m2sblock: ok')
