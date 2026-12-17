"""lavender: the 1080p preview turned, recoloured and packed strip by strip (patch 1489).

The Video and Slo-mo preview is a quarter turn into an 8-bit picture and then, from that picture, the 709 -> P3 colours and
the 10-bit packing (mk_m2sp420.py). With the turn at about 2 ms (mk_m2sturn.py) the second pass was the larger part, 5.3 ms:
it read the 3 MB picture back from memory. Now 64 rows are turned, recoloured and packed while they are in the cache, then
the next 64. The same bytes come out.

usage: python mk_m2sstrip.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub(''' * and the packed surface p from it, a row pair at a time (still in the cache).
 */
static void
m2s_p3_pack(SweetSurface *p, const struct m2pic *d, bool p3)
{''', ''' * and the packed surface p from it, a row pair at a time (still in the cache).
 * (mk_m2sstrip.py) The rows r0 .. r1 (even); the surface is flushed after the last.
 */
static void
m2s_p3_pack(SweetSurface *p, const struct m2pic *d, bool p3, uint32_t r0, uint32_t r1)
{''')
sub('''	for (uint32_t cy = 0; cy < d->h / 2; cy++) {
		uint8_t *c = d->va + cp->offset''', '''	for (uint32_t cy = r0 / 2; cy < r1 / 2; cy++) {
		uint8_t *c = d->va + cp->offset''')
sub('''	sweet_dcache_flush((vm_offset_t)pv, p->allocSize);
	sweet_surface_touch(p);
''', '''	if (r1 < d->h) {
		return;
	}
	sweet_dcache_flush((vm_offset_t)pv, p->allocSize);
	sweet_surface_touch(p);
''')
sub('''static void
m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox = 0, uint32_t oy = 0)
{''', '''static void
m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox, uint32_t oy, uint32_t r0, uint32_t r1)
{                                               /* r0 .. r1 (even): the rows to make; all but for a NEON turn */''')
sub('''			lv_neon_move(src, sbpr, dst, dbpr, w, h, pl ? 2 : 1, (rot == 3) != ((tf & 1) != 0), (rot == 1) != ((tf & 2) != 0));
''', '''			const uint32_t a = pl ? r0 / 2 : r0, b = pl ? r1 / 2 : r1;      /* (mk_m2sstrip.py) */
			const bool urev = (rot == 3) != ((tf & 1) != 0);
			lv_neon_move(src + (urev ? h - b : a) * (pl ? 2 : 1), sbpr, dst + (uint64_t)a * dbpr, dbpr, w, b - a, pl ? 2 : 1,
			    urev, (rot == 1) != ((tf & 2) != 0));
''')
sub('''		if (plain) {
			m2s_move420(&s, &d, rot, tf, x0 >> 16, y0 >> 16);
''', '''		static int p3 = -1;                     /* (mk_m2sp420.py) */
		if (p3 < 0) {
			p3 = 1;
			PE_parse_boot_argn("lv_m2s_p3", &p3, sizeof(p3));
		}
		bool packed = false;
		if (plain && pk != NULL && s_m2s_neon != 0 && (rot & 1) != 0) {         /* (mk_m2sstrip.py) */
			for (uint32_t r0 = 0; r0 < dh; r0 += 64) {
				const uint32_t r1 = r0 + 64 < dh ? r0 + 64 : dh;
				m2s_move420(&s, &d, rot, tf, x0 >> 16, y0 >> 16, r0, r1);
				m2s_p3_pack(pk, &d, p3 != 0, r0, r1);
			}
			packed = true;
			dh = 0;
		} else if (plain) {
			m2s_move420(&s, &d, rot, tf, x0 >> 16, y0 >> 16, 0, dh);
''')
sub('''		if (pk != NULL) {                       /* (mk_m2sp420.py) */
			static int p3 = -1;
			if (p3 < 0) {
				p3 = 1;
				PE_parse_boot_argn("lv_m2s_p3", &p3, sizeof(p3));
			}
			m2s_p3_pack(pk, &d, p3 != 0);
''', '''		if (pk != NULL && !packed) {            /* (mk_m2sp420.py) */
			m2s_p3_pack(pk, &d, p3 != 0, 0, d.h);
''')
open(p, 'w', newline='').write(s)
print('mk_m2sstrip: ok')
