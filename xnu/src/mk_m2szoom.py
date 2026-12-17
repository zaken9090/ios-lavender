"""lavender: the zoomed preview's quarter turn with NEON (patch 1481).

A zoomed camera preview goes through the M2 scaler's filtered path: a scalar loop, 23-26 ms a frame on one Gold and four
Silver cores in Photo, 115 % more kernel_task than at 1x (run pz1217a). LavenderScaleNeon.h does the same rectangle row by
row with table lookups and turns it in 16x16 blocks; chroma is bilinear now too (it was the nearest pair). It takes
4:2:0 to 4:2:0 of one range, a quarter turn with or without mirroring, up to 1.8 source samples a destination one; the
scalar loop stays for the rest and for lv_m2s_neon=0. tests/scaleneon.cpp compares it with a scalar model.

usage: python mk_m2szoom.py XNU_TREE
"""
import os
import sys

T = sys.argv[1]
H = os.path.dirname(os.path.abspath(__file__))


def edit(p, pairs):
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:70])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


with open(T + '/iokit/Kernel/arm/LavenderScaleNeon.h', 'w', newline='\n') as f:
    f.write(open(H + '/LavenderScaleNeon.h', newline='').read())

edit(T + '/iokit/Kernel/arm/LavenderNeon.cpp', [
    ('#include "LavenderIspNeon.h"     /* lavender (mk_ispneon.py) */\n',
     '#include "LavenderIspNeon.h"     /* lavender (mk_ispneon.py) */\n#include "LavenderScaleNeon.h"   /* lavender (mk_m2szoom.py) */\n'),
    ('''/* n bytes (a multiple of 16) backwards, as bytes or as pairs */
''', '''/*
 * lavender (mk_m2szoom.py): destination rows jlo .. jhi of a scaled quarter turn. src: luma, chroma; g: their line bytes,
 * w, h; dst: the rectangle's luma, chroma; line bytes, w, h; x0, y0, stepx, stepy (16.16). false: not for this code.
 */
bool lv_neon_turn(const uint8_t *const src[2], uint8_t *const dst[2], const uint32_t g[12], bool urev, bool vrev, uint32_t jlo,
    uint32_t jhi);
bool
lv_neon_turn(const uint8_t *const src[2], uint8_t *const dst[2], const uint32_t g[12], bool urev, bool vrev, uint32_t jlo,
    uint32_t jhi)
{
	const struct scn_job j = { src[0], src[1], g[0], g[1], g[2], g[3], dst[0], dst[1], g[4], g[5], g[6], g[7], g[8], g[9], g[10],
		                   g[11], urev, vrev };
	if (!scn_can(&j) || ((jlo | jhi) & 1) != 0) {
		return false;
	}
	scn_rows(&j, jlo, jhi);
	return true;
}

/* n bytes (a multiple of 16) backwards, as bytes or as pairs */
'''),
])
edit(T + '/iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''static uint32_t s_m2s_scale = 1;        /* lv_m2s_scale=0: the per-pixel loop */
''', '''static uint32_t s_m2s_scale = 1;        /* lv_m2s_scale=0: the per-pixel loop */
extern "C" bool lv_neon_turn(const uint8_t *const src[2], uint8_t *const dst[2], const uint32_t g[12], bool urev, bool vrev,
    uint32_t jlo, uint32_t jhi);            /* lavender (mk_m2szoom.py), LavenderNeon.cpp */
'''),
    ('''	const int conv = s->full == d->full ? 0 : (s->full ? 1 : 2);   /* 1: full to video, 2: video to full */
''', '''	const int conv = s->full == d->full ? 0 : (s->full ? 1 : 2);   /* 1: full to video, 2: video to full */
	if (s_m2s_neon != 0 && conv == 0 && !nearest && (rot & 1) != 0 && ((dx | dy) & 1) == 0) {     /* lavender (mk_m2szoom.py) */
		const uint8_t *const src[2] = { sY, sC };
		uint8_t *const dst[2] = { d->va + ty->offset + (uint64_t)dy * ty->bytesPerRow + dx,
			                  d->va + tc->offset + (uint64_t)(dy / 2) * tc->bytesPerRow + dx };
		const uint32_t g[12] = { sbpr, cbpr, sw, sh, ty->bytesPerRow, tc->bytesPerRow, dw, dh, x0, y0, stepx, stepy };
		/* (m2s_place) 90 clockwise: u = j, v = dw - 1 - i; 270: u = dh - 1 - j, v = i; then the mirrors */
		if (lv_neon_turn(src, dst, g, (rot == 3) != ((tf & 1) != 0), (rot == 1) != ((tf & 2) != 0), jlo, jhi)) {
			return;
		}
	}
'''),
])
print('mk_m2szoom: ok')
