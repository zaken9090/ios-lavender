"""lavender: the photo's edge tiles repeat their last row and column instead of black.

A HEIC photo is a grid of 512 x 512 tiles. iOS takes the whole ones out of the picture's surface; those over its right and bottom edge
it copies into a surface of 512 x 512 and leaves the rest black. Venus made zero chroma (a green line) of the rows next to that edge in
most front photos (2320 rows: 272 in the last tiles), with a clean input. What lies outside is cut off at decoding, so it can be
anything: the last row and column again, as for pictures smaller than the session.

The tile's place comes from the picture's size (the whole tiles' surface) and its number since the one at 0,0. The rest must be black
where the picture ends, else the tile goes as it is.

boot-arg: lv_ave_tile=0: black, as iOS gives it.

usage: python mk_avetile.py XNU_TREE (after mk_surfplanes.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderAve.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''	uint32_t fPadSize;
''', '''	uint32_t fPadSize;
	uint32_t fPicW, fPicH, fPicFirst;       /* (mk_avetile.py) the picture whose tiles come, and its first tile's number */
''')
sub('''	fNext = fTag = fSeen = ''', '''	fPicW = fPicH = fPicFirst = 0;
	fNext = fTag = fSeen = ''')
sub('''/*
 * The next NAL unit of an Annex-B buffer from''', '''/*
 * lavender (mk_avetile.py): tile n of a picture of pw x ph, in a w x h surface of its own: how much of it is picture. False: all
 * of it, or what lies outside is not the black it should be.
 */
static bool
ave_edge(const uint8_t *y, uint32_t ybpr, const uint8_t *uv, uint32_t uvbpr, uint32_t w, uint32_t h, uint32_t pw, uint32_t ph,
    uint32_t n, uint32_t *vw, uint32_t *vh)
{
	const uint32_t cols = (pw + w - 1) / w, rows = (ph + h - 1) / h, col = n % cols, row = n / cols;
	if (row >= rows) {
		return false;
	}
	*vw = MIN(w, pw - col * w) & ~1u;
	*vh = MIN(h, ph - row * h) & ~1u;
	if ((*vw == w && *vh == h) || *vw < 2 || *vh < 2) {
		return false;
	}
	if (*vh < h) {
		for (uint32_t x = 0; x < w; x++) {
			if (y[(size_t)*vh * ybpr + x] > 16 || uv[(size_t)(*vh / 2) * uvbpr + x] != 0x80) {
				return false;
			}
		}
	}
	if (*vw < w) {
		for (uint32_t r = 0; r < h; r++) {
			if (y[(size_t)r * ybpr + *vw] > 16 || uv[(size_t)(r / 2) * uvbpr + *vw] != 0x80) {
				return false;
			}
		}
	}
	return true;
}

/*
 * The next NAL unit of an Annex-B buffer from''')
sub('''	if (sw - tx >= fW && sh - ty >= fH && ty / 2 + (fH + 1) / 2 <= sch) {
''', '''	static int tile = -1;                   /* lavender (mk_avetile.py) */
	uint32_t vw, vh;
	bool edge;
	vw = sw;
	vh = sh;
	edge = false;
	if (tile < 0) {
		tile = 1;
		PE_parse_boot_argn("lv_ave_tile", &tile, sizeof(tile));
	}
	if (tile != 0 && fTile) {
		if (sw > fW || sh > fH) {
			if (tx == 0 && ty == 0) {
				fPicW = sw;
				fPicH = sh;
				fPicFirst = fno;
			}
		} else if (sw == fW && sh == fH && fPicW != 0 && fno > fPicFirst) {
			const uint8_t *ey = base + p0->offset, *ec = base + p1->offset;
			ave_fresh(ey, p0->bytesPerRow, sh, sw);
			ave_fresh(ec, p1->bytesPerRow, sch, sw);
			edge = ave_edge(ey, p0->bytesPerRow, ec, p1->bytesPerRow, fW, fH, fPicW, fPicH, fno - fPicFirst, &vw, &vh);
		}
	}
	if (!edge && sw - tx >= fW && sh - ty >= fH && ty / 2 + (fH + 1) / 2 <= sch) {
''')
sub('''		ave_pad(fPad, fW, fH, base + p0->offset, p0->bytesPerRow, base + p1->offset, p1->bytesPerRow, sw, sh, sch, tx, ty);
''', '''		ave_pad(fPad, fW, fH, base + p0->offset, p0->bytesPerRow, base + p1->offset, p1->bytesPerRow, vw, vh, edge ? vh / 2 : sch,
		    tx, ty);
''')
sub('''		path = "padded";
''', '''		path = edge ? "edge" : "padded";
''')
open(p, 'w', newline='\n').write(s)
