"""lavender: the scaler's quarter turn on several cores, with its cache write-back.

A Slo-mo preview lost a third of its 60 frames before they got to the display: CMCapture's preview pool has five buffers, one
comes back when the next picture is handed over, and that happened 3 ms before the camera's next frame; given back less than
about 5 ms before it, the buffer is not seen in time and the frame is left out. Fewer new pictures keep each buffer longer, so
it stayed that way. The turn took 8..9 ms on one Gold core. The scaler's Silver band threads (mk_m2sscale.py) now take rows
of it, each band writing its own rows back to memory. lv_m2s_tw: a Silver band's weight, the caller's is 100 (default 50;
0: one core as before).

usage: python mk_m2sturnsplit.py XNU_TREE (after mk_m2slazy.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


M = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
patch(M, '''	bool nearest;
	uint32_t j[M2S_NSB + 2];
} s_sj;
''', '''	bool nearest;
	bool turn;                              /* (mk_m2sturnsplit.py) a quarter turn's rows, not scaled ones */
	uint32_t j[M2S_NSB + 2];
} s_sj;
static void m2s_turn_band(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox, uint32_t oy, uint32_t a,
    uint32_t b);
''')
patch(M, '''		OSMemoryBarrier();
		m2s_scale420(s_sj.s, s_sj.d, s_sj.rot, s_sj.tf, s_sj.x0, s_sj.y0, s_sj.stepx, s_sj.stepy, s_sj.dx, s_sj.dy, s_sj.dw, s_sj.dh,
		    s_sj.nearest, s_sj.j[k + 1], s_sj.j[k + 2]);
''', '''		OSMemoryBarrier();
		if (s_sj.turn) {
			m2s_turn_band(s_sj.s, s_sj.d, s_sj.rot, s_sj.tf, s_sj.x0, s_sj.y0, s_sj.j[k + 1], s_sj.j[k + 2]);
		} else {
			m2s_scale420(s_sj.s, s_sj.d, s_sj.rot, s_sj.tf, s_sj.x0, s_sj.y0, s_sj.stepx, s_sj.stepy, s_sj.dx, s_sj.dy, s_sj.dw,
			    s_sj.dh, s_sj.nearest, s_sj.j[k + 1], s_sj.j[k + 2]);
		}
''')
patch(M, '''m2s_scale420_split(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t x0, uint32_t y0, uint32_t stepx,
    uint32_t stepy, uint32_t dx, uint32_t dy, uint32_t dw, uint32_t dh, bool nearest)
{
''', '''m2s_scale420_split(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t x0, uint32_t y0, uint32_t stepx,
    uint32_t stepy, uint32_t dx, uint32_t dy, uint32_t dw, uint32_t dh, bool nearest, bool turn = false)
{
	static uint32_t turnw = ~0u;            /* (mk_m2sturnsplit.py) */
	if (turnw == ~0u) {
		turnw = 50;
		PE_parse_boot_argn("lv_m2s_tw", &turnw, sizeof(turnw));
		turnw = turnw > 400 ? 400 : turnw;
	}
	const uint32_t weight = turn ? turnw : s_m2s_swt;
''')
patch(M, '''	if (n == 0 || dh < 128) {
''', '''	if (turn && (n == 0 || dh < 512 || turnw == 0)) {
		m2s_turn_band(s, d, rot, tf, x0, y0, 0, dh);
		return;
	}
	if (n == 0 || dh < 128) {
''')
patch(M, '''	uint32_t tw = 100 + n * s_m2s_swt, acc = 100;
''', '''	uint32_t tw = 100 + n * weight, acc = 100;
''')
patch(M, '''		acc += s_m2s_swt;
''', '''		acc += weight;
''')
patch(M, '''	s_sj.dx = dx; s_sj.dy = dy; s_sj.dw = dw; s_sj.dh = dh; s_sj.nearest = nearest; s_sj.n = n;
''', '''	s_sj.dx = dx; s_sj.dy = dy; s_sj.dw = dw; s_sj.dh = dh; s_sj.nearest = nearest; s_sj.n = n; s_sj.turn = turn;
''')
patch(M, '''	m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, s_sj.j[1]);
''', '''	if (turn) {
		m2s_turn_band(s, d, rot, tf, x0, y0, 0, s_sj.j[1]);
	} else {
		m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, s_sj.j[1]);
	}
''')
patch(M, '''		s_m2s_sthreads = 0;
		m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, dh);
''', '''		s_m2s_sthreads = 0;
		if (turn) {
			m2s_turn_band(s, d, rot, tf, x0, y0, 0, dh);
			return;
		}
		m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, dh);
''')
patch(M, '''static void
m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox = 0, uint32_t oy = 0)
{
''', '''/*
 * lavender (mk_m2sturnsplit.py): the destination's rows a..b (even) of a quarter turn, written back to memory. A row of the
 * destination is a column of the source, the last one first when x is reversed.
 */
static void
m2s_turn_band(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox, uint32_t oy, uint32_t a, uint32_t b)
{
	const bool urev = (rot == 3) != ((tf & 1) != 0), vrev = (rot == 1) != ((tf & 2) != 0);
	if (b <= a) {
		return;
	}
	for (uint32_t pl = 0; pl < 2; pl++) {
		const struct sweet_surface_plane *sp = &s->s->planes[pl], *dp = &d->s->planes[pl];
		const uint32_t w = d->w >> pl, h = d->h >> pl, y = a >> pl, n = (b - a) >> pl, px = 1 + pl;
		const uint8_t *src = s->va + sp->offset + (uint64_t)(oy >> pl) * sp->bytesPerRow + ox;
		uint8_t *dst = d->va + dp->offset + (uint64_t)y * dp->bytesPerRow;
		lv_neon_move(src + (uint64_t)(urev ? h - y - n : y) * px, sp->bytesPerRow, dst, dp->bytesPerRow, w, n, px, urev, vrev);
		if (d->full && !s->full) {              /* (mk_m2sfull.py) */
			lv_neon_full(dst, dp->bytesPerRow, w * px, n, pl != 0);
		}
		sweet_dcache_flush((vm_offset_t)dst, n * dp->bytesPerRow);
	}
}

static void
m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox = 0, uint32_t oy = 0)
{
	if (s_m2s_neon != 0 && (rot & 1) != 0) {        /* (mk_m2sturnsplit.py) */
		m2s_scale420_split(s, d, rot, tf, ox, oy, 0, 0, 0, 0, d->w, d->h, true, true);
		return;
	}
''')
patch(M, '''		if (s_m2s_neon != 0 && (rot & 1) != 0) {        /* (mk_m2sturn.py) the same turns as in m2s_scale420 */
			lv_neon_move(src, sbpr, dst, dbpr, w, h, pl ? 2 : 1, (rot == 3) != ((tf & 1) != 0), (rot == 1) != ((tf & 2) != 0));
			if (d->full && !s->full) {              /* (mk_m2sfull.py) */
				lv_neon_full(dst, dbpr, pl ? 2 * w : w, h, pl != 0);
			}
			continue;
		}
''', '')
patch(M, '''		uint64_t t2 = mach_absolute_time();
		if (d.va != dva) {
			memcpy(dva, d.va, d.s->allocSize);
			d.va = dva;
		}
		sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
''', '''		uint64_t t2 = mach_absolute_time();
		const bool back = plain && s_m2s_neon != 0 && (rot & 1) != 0 && d.va == dva;    /* (mk_m2sturnsplit.py) by the bands */
		if (d.va != dva) {
			memcpy(dva, d.va, d.s->allocSize);
			d.va = dva;
		}
		if (!back) {
			sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
		}
''')
print("ok")
