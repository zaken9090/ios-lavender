"""lavender: the camera preview's quarter turn with NEON (patch 1488).

Without a zoom the M2 scaler turns a camera frame by moving its bytes (m2s_move420), one at a time on one Gold core: 10-14 ms
for a 1080p frame, 30 times a second in Video and 60 in Slo-mo, 4-5 ms for Photo's 1504x1128. LavenderTurnNeon.h moves
16x16 blocks with the memory accesses in cache-line tiles. The scalar loop stays for the half turns and for lv_m2s_neon=0.
tests/turnneon.cpp compares the bytes.

usage: python mk_m2sturn.py XNU_TREE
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


with open(T + '/iokit/Kernel/arm/LavenderTurnNeon.h', 'w', newline='\n') as f:
    f.write(open(H + '/LavenderTurnNeon.h', newline='').read())

edit(T + '/iokit/Kernel/arm/LavenderNeon.cpp', [
    ('#include "LavenderScaleNeon.h"   /* lavender (mk_m2szoom.py) */\n',
     '#include "LavenderScaleNeon.h"   /* lavender (mk_m2szoom.py) */\n#include "LavenderTurnNeon.h"    /* lavender (mk_m2sturn.py) */\n'),
    ('''/* n bytes (a multiple of 16) backwards, as bytes or as pairs */
''', '''/* lavender (mk_m2sturn.py): a plane turned; w, h of the destination in samples of px (1, 2) bytes */
void lv_neon_move(const uint8_t *s, uint32_t sbpr, uint8_t *d, uint32_t dbpr, uint32_t w, uint32_t h, uint32_t px, bool urev,
    bool vrev);
void
lv_neon_move(const uint8_t *s, uint32_t sbpr, uint8_t *d, uint32_t dbpr, uint32_t w, uint32_t h, uint32_t px, bool urev,
    bool vrev)
{
	const struct trn_job j = { s, d, sbpr, dbpr, w, h, urev, vrev };
	trn_plane(&j, px);
}

/* n bytes (a multiple of 16) backwards, as bytes or as pairs */
'''),
])
edit(T + '/iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''/* 4:2:0 to 4:2:0 of the same size and range: luma bytes and chroma pairs moved, in 32x32 tiles */
''', '''extern "C" void lv_neon_move(const uint8_t *s, uint32_t sbpr, uint8_t *d, uint32_t dbpr, uint32_t w, uint32_t h, uint32_t px,
    bool urev, bool vrev);                  /* lavender (mk_m2sturn.py), LavenderNeon.cpp */

/* 4:2:0 to 4:2:0 of the same size and range: luma bytes and chroma pairs moved, in 32x32 tiles */
'''),
    ('''		uint8_t *dst = d->va + (pl ? dc->offset : dyp->offset);
''', '''		uint8_t *dst = d->va + (pl ? dc->offset : dyp->offset);
		if (s_m2s_neon != 0 && (rot & 1) != 0) {        /* (mk_m2sturn.py) the same turns as in m2s_scale420 */
			lv_neon_move(src, sbpr, dst, dbpr, w, h, pl ? 2 : 1, (rot == 3) != ((tf & 1) != 0), (rot == 1) != ((tf & 2) != 0));
			continue;
		}
'''),
])
print('mk_m2sturn: ok')
