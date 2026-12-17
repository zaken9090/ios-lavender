"""lavender: an upright video's quarter turn with the range conversion in NEON (patch 1490).

backboardd has every frame of an upright video turned from '420v' (the decoder's) to '420f'. Only for the range the M2 scaler
took its filtered path: 16 ms on one Gold and four Silver cores. At 1:1 that is mk_m2sturn.py's move and a conversion of each
row (LavenderTurnNeon.h, trn_full); the bytes are those of the scalar loop (tests/turnneon.cpp).

usage: python mk_m2sfull.py XNU_TREE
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
    ('''	const struct trn_job j = { s, d, sbpr, dbpr, w, h, urev, vrev };
	trn_plane(&j, px);
}
''', '''	const struct trn_job j = { s, d, sbpr, dbpr, w, h, urev, vrev };
	trn_plane(&j, px);
}

/* lavender (mk_m2sfull.py): a plane's rows of n bytes from video to full range, in place */
void lv_neon_full(uint8_t *p, uint32_t bpr, uint32_t n, uint32_t h, bool chroma);
void
lv_neon_full(uint8_t *p, uint32_t bpr, uint32_t n, uint32_t h, bool chroma)
{
	for (uint32_t y = 0; y < h; y++, p += bpr) {
		trn_full(p, n, chroma);
	}
}
'''),
])
edit(T + '/iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''    bool urev, bool vrev);                  /* lavender (mk_m2sturn.py), LavenderNeon.cpp */
''', '''    bool urev, bool vrev);                  /* lavender (mk_m2sturn.py), LavenderNeon.cpp */
extern "C" void lv_neon_full(uint8_t *p, uint32_t bpr, uint32_t n, uint32_t h, bool chroma);    /* (mk_m2sfull.py) */
'''),
    ('''			lv_neon_move(src, sbpr, dst, dbpr, w, h, pl ? 2 : 1, (rot == 3) != ((tf & 1) != 0), (rot == 1) != ((tf & 2) != 0));
''', '''			lv_neon_move(src, sbpr, dst, dbpr, w, h, pl ? 2 : 1, (rot == 3) != ((tf & 1) != 0), (rot == 1) != ((tf & 2) != 0));
			if (d->full && !s->full) {              /* (mk_m2sfull.py) */
				lv_neon_full(dst, dbpr, pl ? 2 * w : w, h, pl != 0);
			}
'''),
    ('''		bool plain = s.kind == M2_YUV420 && d.kind == M2_YUV420 && s.full == d.full && (x0 & 0x1ffff) == 0 && (y0 & 0x1ffff) == 0 &&
''', '''		bool plain = s.kind == M2_YUV420 && d.kind == M2_YUV420 &&
		    (s.full == d.full || (d.full && s_m2s_neon != 0 && (rot & 1) != 0)) &&      /* (mk_m2sfull.py) */
		    (x0 & 0x1ffff) == 0 && (y0 & 0x1ffff) == 0 &&
'''),
])
print('mk_m2sfull: ok')
