"""lavender: 4:2:0 pictures in the colour matrix they are tagged with (patch 1491).

The display's VIG1, the CPU's composition (also the screenshots) and the M2 scaler's 4:2:0 to BGRA all took BT.601. iOS and
our camera code video range ('420v') in BT.709: the preview of Video and Slo-mo and HD movies had reds 11 % and greens up to
a third off. CoreVideo writes the matrix into the surface's bulk attachments (the byte at +0x3a, the code points of
ITU-T H.273: 1 BT.709, 5 and 6 BT.601, 9 BT.2020, 12 P3's); without one: BT.709 for video range from 1280x720, else BT.601.
The M2 scaler's 8-bit twin of a packed surface gets the attachments of that surface. Each new kind is logged:
"LV MATRIX: CREATOR WxH 'fmt' tags .. -> 709". Boot-arg lv_fb_matrix=0: BT.601 for all, as before.

usage: python mk_fbmatrix.py XNU_TREE
"""
import sys

T = sys.argv[1] + '/iokit/Kernel/arm/'


def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:80])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)


edit('SweetSurface.h', [('''/* A device wrote the pixels: move the seed (mk_venus4.py). */
''', '''/* lavender (mk_fbmatrix.py): the YCbCr matrix of a surface, 709 or 601; its colour tags for another one */
uint32_t sweet_surface_matrix(SweetSurface *s);
void sweet_surface_tags(SweetSurface *to, SweetSurface *from);

/* A device wrote the pixels: move the seed (mk_venus4.py). */
''')])
edit('SweetSurface.cpp', [('''/* lavender: a device wrote the pixels (Venus, xnu/src/mk_venus4.py): a new seed, as an unlock after a write */
''', '''/* lavender (mk_fbmatrix.py) */
uint32_t
sweet_surface_matrix(SweetSurface *s)
{
	static int on = -1;
	if (on < 0) {
		int v = 1;
		PE_parse_boot_argn("lv_fb_matrix", &v, sizeof(v));
		on = v;
	}
	if (on == 0 || s->state == NULL) {
		return 601;
	}
	const uint8_t *b = (const uint8_t *)s->state->getBytesNoCopy() + SWEET_SURFACE_STATE_BULK;
	const uint8_t m = b[0x3a];
	const uint32_t r = m == 1 || m == 12 ? 709 : m >= 4 && m <= 7 ? 601 :
	    s->pixelFormat == 0x34323076u && (uint64_t)s->width * s->height >= 1280u * 720u ? 709 : 601;
	/* each new kind once */
	static uint64_t seen[24];
	static uint32_t nseen;
	const uint64_t k = (uint64_t)s->pixelFormat << 32 ^ (uint64_t)s->width << 18 ^ (uint64_t)s->height << 4 ^ (uint64_t)m << 56 ^
	    (uint64_t)b[0x38] << 48 ^ (uint64_t)b[0x39] << 40 ^ (uint64_t)(uint8_t)s->creator[0];
	uint32_t i = 0;
	while (i < nseen && i < 24 && seen[i] != k) {
		i++;
	}
	if (i == nseen && nseen < 24) {
		seen[nseen++] = k;
		const uint32_t f = s->pixelFormat;
		IOLog("LV MATRIX: %s %ux%u '%c%c%c%c' tags %u %u %u %u %u %u %u %u -> %u\\n", s->creator, s->width, s->height, f >> 24,
		    (f >> 16) & 0xff, (f >> 8) & 0xff, f & 0xff, b[0x38], b[0x39], b[0x3a], b[0x3b], b[0x3c], b[0x3d], b[0x3e], b[0x3f], r);
	}
	return r;
}

void
sweet_surface_tags(SweetSurface *to, SweetSurface *from)
{
	if (to->state != NULL && from->state != NULL) {
		memcpy((uint8_t *)to->state->getBytesNoCopy() + SWEET_SURFACE_STATE_BULK,
		    (const uint8_t *)from->state->getBytesNoCopy() + SWEET_SURFACE_STATE_BULK, SWEET_SURFACE_BULK_SIZE);
	}
}

/* lavender: a device wrote the pixels (Venus, xnu/src/mk_venus4.py): a new seed, as an unlock after a write */
''')])
edit('SweetFramebuffer.cpp', [
    ('''    const uint8_t *yb, uint32_t yRow, const uint8_t *cb, uint32_t cRow, uint32_t srcW, uint32_t srcH, bool full,
    int32_t sx, int32_t sy, int32_t sw, int32_t sh, int32_t dx, int32_t dy, int32_t dw, int32_t dh)
''', '''    const uint8_t *yb, uint32_t yRow, const uint8_t *cb, uint32_t cRow, uint32_t srcW, uint32_t srcH, bool full, bool m709,
    int32_t sx, int32_t sy, int32_t sw, int32_t sh, int32_t dx, int32_t dy, int32_t dw, int32_t dh)
'''),
    (''' * logical rect (dx, dy, dw, dh) of the panel buffer, nearest neighbour, YCbCr BT.601 -> BGRA.
 */''', ''' * logical rect (dx, dy, dw, dh) of the panel buffer, nearest neighbour, YCbCr BT.601 or BT.709 (mk_fbmatrix.py) -> BGRA.
 */'''),
    ('''				R = Y + ((359 * V) >> 8);
				G = Y - ((88 * U + 183 * V) >> 8);
				B = Y + ((454 * U) >> 8);
''', '''				R = Y + (((m709 ? 403 : 359) * V) >> 8);
				G = Y - ((m709 ? 48 * U + 120 * V : 88 * U + 183 * V) >> 8);
				B = Y + (((m709 ? 475 : 454) * U) >> 8);
'''),
    ('''				R = Y + ((409 * V) >> 8);
				G = Y - ((100 * U + 208 * V) >> 8);
				B = Y + ((516 * U) >> 8);
''', '''				R = Y + (((m709 ? 459 : 409) * V) >> 8);
				G = Y - ((m709 ? 55 * U + 136 * V : 100 * U + 208 * V) >> 8);
				B = Y + (((m709 ? 541 : 516) * U) >> 8);
'''),
    ('''cp->bytesPerRow, yp->width, yp->height, s->pixelFormat == 0x34323066u,
''', '''cp->bytesPerRow, yp->width, yp->height, s->pixelFormat == 0x34323066u,
				    sweet_surface_matrix(s) == 709,
'''),
    ('''cp->bytesPerRow, yp->width, yp->height, full,
''', '''cp->bytesPerRow, yp->width, yp->height, full,
			    sweet_surface_matrix(s) == 709,
'''),
    ('''	/* CSC_10: BT.601 full range ('420f') or video range ('420v') to RGB */
''', '''	/* CSC_10: full range ('420f') or video range ('420v') to RGB, BT.601 or BT.709 (mk_fbmatrix.py), 512ths */
	static const uint16_t mf7[9] = { 0x200, 0, 0x326, 0x200, 0xffa0, 0xff10, 0x200, 0x3b6, 0 };
	static const uint16_t ml7[9] = { 0x254, 0, 0x396, 0x254, 0xff93, 0xfeef, 0x254, 0x43a, 0 };
	const bool m709 = sweet_surface_matrix(s) == 709;
'''),
    ('''	const uint16_t *m = full ? mfr : mlr, *l =''', '''	const uint16_t *m = m709 ? (full ? mf7 : ml7) : full ? mfr : mlr, *l ='''),
])
edit('LavenderM2Scaler.cpp', [
    ('''	t->retain();
	p->showID = t->id;
''', '''	t->retain();
	sweet_surface_tags(t, p);               /* lavender (mk_fbmatrix.py) */
	p->showID = t->id;
'''),
    ('''		/* 64x64 tiles: a rotation walks the source down a column */
''', '''		/* (mk_fbmatrix.py) the source's matrix for BGRA; both surfaces' tags in the log */
		const bool m709 = s.kind != M2_BGRA && sweet_surface_matrix(s.s) == 709;
		if (d.kind != M2_BGRA) {
			(void)sweet_surface_matrix(d.s);
		}
		const int kr = m709 ? 403 : 359, kgu = m709 ? 48 : 88, kgv = m709 ? 120 : 183, kb = m709 ? 475 : 454;
		/* 64x64 tiles: a rotation walks the source down a column */
'''),
    ('''					px[0] = (uint8_t)clamp8(Y + ((454 * cu) >> 8));
					px[1] = (uint8_t)clamp8(Y - ((88 * cu + 183 * cv) >> 8));
					px[2] = (uint8_t)clamp8(Y + ((359 * cv) >> 8));
''', '''					px[0] = (uint8_t)clamp8(Y + ((kb * cu) >> 8));
					px[1] = (uint8_t)clamp8(Y - ((kgu * cu + kgv * cv) >> 8));
					px[2] = (uint8_t)clamp8(Y + ((kr * cv) >> 8));
'''),
])
print('mk_fbmatrix: ok')
