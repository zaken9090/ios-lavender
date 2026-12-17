"""lavender: 4:2:0 pictures in the colours they are tagged with (patch 1491).

The display's VIG1, the CPU's composition (also the screenshots) and the M2 scaler's 4:2:0 to BGRA all took BT.601 and the
panel's own primaries. iOS codes video in BT.709, and its preview of Video and Slo-mo as well as the photo stream is in P3,
while the interface is drawn in sRGB on this panel: the preview of Video had reds a quarter weaker than that of
Photo. CoreVideo writes the tags into the surface's bulk attachments (code points of ITU-T H.273): +0x3a the matrix (1
BT.709, 5 and 6 BT.601), +0x3b the primaries (1 BT.709, 11 and 12 P3). Without a matrix: BT.709 for video range from
1280x720, else BT.601. P3 goes to sRGB on the coded values, in the same matrix (VIG1 has one): exact near grey, the
inverse of the scaler's BT.709 to P3. The scaler's 8-bit twin of a packed surface gets the attachments of that surface.
The state page has the matrix a second time, at +0x24: IOSurfaceGetYCbCrMatrix reads it, CoreVideo compares it with +0x3a
before it sends a new one, and CoreAnimation picks its shader (and the scaled picture's tag) by it. The two were not kept the
same here, so the field stayed 0 and everything the GPU drew of a BT.709 video was decoded as BT.601 (a playing video in the
app switcher: 200,30,30 as 186,12,32, run vs1217c). Each call that changes one now writes the other.
Each new kind is logged: "LV COLOUR: CREATOR WxH 'fmt' tags .. -> ..". lv_fb_matrix=0: BT.601 for all, as before.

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
''', '''/* lavender (mk_fbmatrix.py): a 4:2:0 surface's colours: +1 BT.709's matrix (else BT.601's), +2 P3 primaries; its tags for another */
uint32_t sweet_surface_colour(SweetSurface *s);
void sweet_surface_tags(SweetSurface *to, SweetSurface *from);

/* A device wrote the pixels: move the seed (mk_venus4.py). */
''')])
edit('SweetSurface.cpp', [('''			memcpy(bulk + field[i][0], in + field[i][0], field[i][1] - field[i][0]);
		}
	}
''', '''			memcpy(bulk + field[i][0], in + field[i][0], field[i][1] - field[i][0]);
		}
	}
	if ((mask & 0x20) && size >= 0x3b) {
		*sweet_state32(s, SWEET_SURFACE_STATE_YCBCR) = bulk[0x3a];     /* lavender (mk_fbmatrix.py) */
	}
'''), ('''			*sweet_state32(s, SWEET_SURFACE_STATE_YCBCR) = (uint32_t)args->scalarInput[1];
''', '''			*sweet_state32(s, SWEET_SURFACE_STATE_YCBCR) = (uint32_t)args->scalarInput[1];
			*((uint8_t *)s->state->getBytesNoCopy() + SWEET_SURFACE_STATE_BULK + 0x3a) =
			    (uint8_t)args->scalarInput[1];     /* lavender (mk_fbmatrix.py) */
''')])
edit('SweetSurface.cpp', [('''/* lavender: a device wrote the pixels (Venus, xnu/src/mk_venus4.py): a new seed, as an unlock after a write */
''', '''/* lavender (mk_fbmatrix.py) */
uint32_t
sweet_surface_colour(SweetSurface *s)
{
	static int on = -1;
	if (on < 0) {
		int v = 1;
		PE_parse_boot_argn("lv_fb_matrix", &v, sizeof(v));
		on = v;
	}
	if (on == 0 || s->state == NULL) {
		return 0;
	}
	const uint8_t *b = (const uint8_t *)s->state->getBytesNoCopy() + SWEET_SURFACE_STATE_BULK;
	const uint8_t m = b[0x3a];
	const bool hd = m == 1 || m == 12 || (!(m >= 4 && m <= 7) && s->pixelFormat == 0x34323076u &&
	    (uint64_t)s->width * s->height >= 1280u * 720u);
	const uint32_t r = (hd ? 1 : 0) | (b[0x3b] == 11 || b[0x3b] == 12 ? 2 : 0);
	/* each new kind once */
	static uint64_t seen[24];
	static uint32_t nseen;
	const uint64_t k = (uint64_t)s->pixelFormat << 32 ^ (uint64_t)s->width << 18 ^ (uint64_t)s->height << 4 ^ (uint64_t)m << 56 ^
	    (uint64_t)b[0x3b] << 48 ^ (uint64_t)b[0x3c] << 40 ^ (uint64_t)(uint8_t)s->creator[0];
	uint32_t i = 0;
	while (i < nseen && i < 24 && seen[i] != k) {
		i++;
	}
	if (i == nseen && nseen < 24) {
		seen[nseen++] = k;
		const uint32_t f = s->pixelFormat;
		IOLog("LV COLOUR: %s %ux%u '%c%c%c%c' tags: matrix %u primaries %u transfer %u -> BT.%u%s\\n", s->creator, s->width, s->height,
		    f >> 24, (f >> 16) & 0xff, (f >> 8) & 0xff, f & 0xff, b[0x3a], b[0x3b], b[0x3c], hd ? 709 : 601, (r & 2) ? ", P3" : "");
	}
	return r;
}

void
sweet_surface_tags(SweetSurface *to, SweetSurface *from)
{
	if (to->state != NULL && from->state != NULL) {
		memcpy((uint8_t *)to->state->getBytesNoCopy() + SWEET_SURFACE_STATE_BULK,
		    (const uint8_t *)from->state->getBytesNoCopy() + SWEET_SURFACE_STATE_BULK, SWEET_SURFACE_BULK_SIZE);
		memcpy((uint8_t *)to->state->getBytesNoCopy() + SWEET_SURFACE_STATE_YCBCR,
		    (const uint8_t *)from->state->getBytesNoCopy() + SWEET_SURFACE_STATE_YCBCR, 4);
	}
}

/* lavender: a device wrote the pixels (Venus, xnu/src/mk_venus4.py): a new seed, as an unlock after a write */
''')])
edit('SweetFramebuffer.cpp', [
    ('''    const uint8_t *yb, uint32_t yRow, const uint8_t *cb, uint32_t cRow, uint32_t srcW, uint32_t srcH, bool full,
    int32_t sx, int32_t sy, int32_t sw, int32_t sh, int32_t dx, int32_t dy, int32_t dw, int32_t dh)
''', '''    const uint8_t *yb, uint32_t yRow, const uint8_t *cb, uint32_t cRow, uint32_t srcW, uint32_t srcH, bool full, uint32_t colour,
    int32_t sx, int32_t sy, int32_t sw, int32_t sh, int32_t dx, int32_t dy, int32_t dw, int32_t dh)
'''),
    (''' * logical rect (dx, dy, dw, dh) of the panel buffer, nearest neighbour, YCbCr BT.601 -> BGRA.
 */''', ''' * logical rect (dx, dy, dw, dh) of the panel buffer, nearest neighbour, -> BGRA; colour: sweet_surface_colour (mk_fbmatrix.py).
 */'''),
    ('''			if (full) {
				R = Y + ((359 * V) >> 8);
				G = Y - ((88 * U + 183 * V) >> 8);
				B = Y + ((454 * U) >> 8);
			} else {
				Y = ((Y - 16) * 298) >> 8;
				R = Y + ((409 * V) >> 8);
				G = Y - ((100 * U + 208 * V) >> 8);
				B = Y + ((516 * U) >> 8);
			}
''', '''			if (!full) {
				Y = ((Y - 16) * 298) >> 8;
			}
			R = Y + ((k[0] * U + k[1] * V) >> 8);
			G = Y - ((k[2] * U + k[3] * V) >> 8);
			B = Y + ((k[4] * U + k[5] * V) >> 8);
'''),
    ('''	static uint32_t col[2048];
	if (pw > 2048 || lw == 0''', '''	static uint32_t col[2048];
	/* (mk_fbmatrix.py) Cb, Cr in red, off green, in blue; 256ths; video range, full range; BT.601, BT.709, the two from P3 */
	static const int16_t kt[2][4][6] = {
		{ { 0, 409, 100, 208, 516, 0 }, { 0, 459, 55, 136, 541, 0 }, { 23, 547, 105, 234, 575, 8 }, { 12, 593, 57, 161, 598, 2 } },
		{ { 0, 359, 88, 183, 454, 0 }, { 0, 403, 48, 120, 475, 0 }, { 20, 481, 92, 206, 505, 7 }, { 11, 521, 50, 142, 525, 2 } } };
	const int16_t *k = kt[full ? 1 : 0][colour & 3];
	if (pw > 2048 || lw == 0'''),
    ('''cp->bytesPerRow, yp->width, yp->height, s->pixelFormat == 0x34323066u,
''', '''cp->bytesPerRow, yp->width, yp->height, s->pixelFormat == 0x34323066u,
				    sweet_surface_colour(s),
'''),
    ('''cp->bytesPerRow, yp->width, yp->height, full,
''', '''cp->bytesPerRow, yp->width, yp->height, full,
			    sweet_surface_colour(s),
'''),
    ('''	/* CSC_10: BT.601 full range ('420f') or video range ('420v') to RGB */
''', '''	/* CSC_10: full range ('420f') or video range ('420v') to RGB, 512ths; (mk_fbmatrix.py) BT.709, and the two from P3 */
	static const uint16_t mx[2][3][9] = {
		{ { 0x254, 0, 0x396, 0x254, 0xff93, 0xfeef, 0x254, 0x43a, 0 }, { 0x254, 0x2d, 0x447, 0x254, 0xff2f, 0xfe2c, 0x254, 0x47e, 0x11 },
		  { 0x254, 0x19, 0x4a2, 0x254, 0xff8e, 0xfebd, 0x254, 0x4ac, 3 } },
		{ { 0x200, 0, 0x326, 0x200, 0xffa0, 0xff10, 0x200, 0x3b6, 0 }, { 0x200, 0x28, 0x3c2, 0x200, 0xff48, 0xfe65, 0x200, 0x3f2, 0xf },
		  { 0x200, 0x16, 0x412, 0x200, 0xff9c, 0xfee4, 0x200, 0x41b, 3 } } };
	const uint32_t colour = sweet_surface_colour(s);
'''),
    ('''	const uint16_t *m = full ? mfr : mlr, *l =''', '''	const uint16_t *m = colour != 0 ? mx[full ? 1 : 0][colour - 1] : full ? mfr : mlr, *l ='''),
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
		const bool m709 = s.kind != M2_BGRA && (sweet_surface_colour(s.s) & 1) != 0;
		if (d.kind != M2_BGRA) {
			(void)sweet_surface_colour(d.s);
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
