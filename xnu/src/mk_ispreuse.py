r"""lavender: the camera conversion computes each Bayer cell once (patch 1428).

The sensor mode gives 1000x750 2x2 Bayer cells; the outputs are larger (video 2304x1296 from a 1000x562 crop,
preview 1504x1128), so most output pixels repeat their neighbour's cell (nearest). The bands computed every output
pixel and every output row anyway: in video the kernel used ~260 % CPU at 30 fps. Now a row whose raw line pair is
the one of the row before is copied (its luma / chroma rows and its sums), and inside a row a pixel of the same cell
as the one before takes its values. Same output bytes, same statistics.

usage: python mk_ispreuse.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, s.count(old), old[:70])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch('iokit/Kernel/arm/LavenderIsp.cpp', [
('''	uint32_t have = ~0u;
	for (uint32_t y = y0; y < y1; y++) {''', '''	uint32_t have = ~0u;
	uint64_t rowY = 0, rowG = 0;            /* lavender (mk_ispreuse.py): the sums of the last computed row */
	for (uint32_t y = y0; y < y1; y++) {'''),
('''		/* the two raw lines into this band's memory first */
		if (have != ry) {
			memcpy(lines[k][0], s_job.raw + (uint64_t)ry * rs, n);
			memcpy(lines[k][1], s_job.raw + (uint64_t)(ry + 1) * rs, n);
			have = ry;
		}
		const uint8_t *r0 = lines[k][0], *r1 = lines[k][1];
		uint8_t *yout = s_job.va + s_job.yp->offset + (uint64_t)y * s_job.yp->bytesPerRow;
		uint8_t *cout = (y & 1) ? NULL : s_job.va + s_job.cp->offset + (uint64_t)(y / 2) * s_job.cp->bytesPerRow;
		uint8_t *yo = yrow[k], *co = cout != NULL ? crow[k] : NULL;
		for (uint32_t x = 0; x < W; x++) {
			uint32_t b = s_colb[x];''', '''		uint8_t *yout = s_job.va + s_job.yp->offset + (uint64_t)y * s_job.yp->bytesPerRow;
		uint8_t *cout = (y & 1) ? NULL : s_job.va + s_job.cp->offset + (uint64_t)(y / 2) * s_job.cp->bytesPerRow;
		uint8_t *yo = yrow[k], *co = crow[k];
		/* lavender (mk_ispreuse.py): the same raw line pair as the row before: its rows and sums again */
		if (have == ry) {
			ysum += rowY;
			gsum += rowG;
		} else {
		/* the two raw lines into this band's memory first */
		memcpy(lines[k][0], s_job.raw + (uint64_t)ry * rs, n);
		memcpy(lines[k][1], s_job.raw + (uint64_t)(ry + 1) * rs, n);
		have = ry;
		const uint8_t *r0 = lines[k][0], *r1 = lines[k][1];
		uint32_t lastb = ~0u;
		int Y = 0, cb = 0, cr = 0;
		uint64_t ys0 = ysum, gs0 = gsum;
		for (uint32_t x = 0; x < W; x++) {
			uint32_t b = s_colb[x];
			if (b == lastb) {               /* (mk_ispreuse.py) the same cell as the pixel before */
				ysum += (uint32_t)Y;
				gsum += rowG;
				yo[x] = (uint8_t)(full ? Y : 16 + ((Y * 219) >> 8));
				if (!(x & 1)) {
					co[x] = (uint8_t)cb;
					co[x + 1] = (uint8_t)cr;
				}
				continue;
			}
			lastb = b;'''),
('''			gsum += (uint32_t)(G > 64 ? G - 64 : 0);
			R = lr[R];''', '''			rowG = (uint32_t)(G > 64 ? G - 64 : 0);         /* (mk_ispreuse.py) this cell's (kept for its repeats) */
			gsum += rowG;
			R = lr[R];'''),
('''			int Y = (77 * R + 150 * G + 29 * B) >> 8;
			ysum += (uint32_t)Y;
			yo[x] = (uint8_t)(full ? Y : 16 + ((Y * 219) >> 8));
			if (co != NULL && !(x & 1)) {
				int cb = 128 + ((-43 * R - 85 * G + 128 * B) >> 8), cr = 128 + ((128 * R - 107 * G - 21 * B) >> 8);
				if (!full) {
					cb = 128 + (((cb - 128) * 224) >> 8);
					cr = 128 + (((cr - 128) * 224) >> 8);
				}
				co[x] = (uint8_t)(cb < 0 ? 0 : cb > 255 ? 255 : cb);
				co[x + 1] = (uint8_t)(cr < 0 ? 0 : cr > 255 ? 255 : cr);
			}
		}
		memcpy(yout, yo, W);''', '''			Y = (77 * R + 150 * G + 29 * B) >> 8;
			ysum += (uint32_t)Y;
			yo[x] = (uint8_t)(full ? Y : 16 + ((Y * 219) >> 8));
			/* (mk_ispreuse.py) chroma for every computed row (a copied even row needs it), once per cell */
			cb = 128 + ((-43 * R - 85 * G + 128 * B) >> 8);
			cr = 128 + ((128 * R - 107 * G - 21 * B) >> 8);
			if (!full) {
				cb = 128 + (((cb - 128) * 224) >> 8);
				cr = 128 + (((cr - 128) * 224) >> 8);
			}
			cb = cb < 0 ? 0 : cb > 255 ? 255 : cb;
			cr = cr < 0 ? 0 : cr > 255 ? 255 : cr;
			if (!(x & 1)) {
				co[x] = (uint8_t)cb;
				co[x + 1] = (uint8_t)cr;
			}
		}
		rowY = ysum - ys0;
		rowG = gsum - gs0;
		}
		memcpy(yout, yo, W);'''),
])
