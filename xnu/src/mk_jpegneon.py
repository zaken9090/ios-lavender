"""lavender: the JPEG encoder's blocks with NEON (patch 1485).

In Photo iOS makes a JPEG of every preview frame for Live Photo (1504x1128, 0.7 MB, 30 a second), and the scalar encoder
(mk_jpeg.py, mk_jpegpar.py) was more than half of what the kernel did there: kernel_task 260 %, of it 150 % JPEG (profile
rm1217a), heat for as long as the camera is open. LavenderJpegNeon.h does a row of 4:2:0 units: the same DCT, reciprocal
quantisation and Huffman codes eight at a time, the output byte for byte the scalar encoder's (tests/jpegneon.cpp). It
takes full-range 4:2:0 at even offsets; edges, video range and the other layouts stay scalar. Boot-arg lv_jpeg_neon=0: off.

usage: python mk_jpegneon.py XNU_TREE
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


with open(T + '/iokit/Kernel/arm/LavenderJpegNeon.h', 'w', newline='\n') as f:
    f.write(open(H + '/LavenderJpegNeon.h', newline='').read())

edit(T + '/iokit/Kernel/arm/LavenderNeon.cpp', [
    ('#include "LavenderScaleNeon.h"   /* lavender (mk_m2szoom.py) */\n',
     '#include "LavenderScaleNeon.h"   /* lavender (mk_m2szoom.py) */\n'
     '#include "LavenderJpegNeon.h"    /* lavender (mk_jpegneon.py) */\n'),
    ('uint32_t lv_neon_row_pack10(uint32_t *dst, const uint8_t *src, uint32_t n, bool full);\n',
     '''uint32_t lv_jpgn_row(struct lvj_out *o, const uint8_t *y, uint32_t ybpr, const uint8_t *c, uint32_t cbpr, uint32_t mcus,
    const struct lvj_ntab *tl, const struct lvj_ntab *tc, int32_t *pred);

uint32_t
lv_jpgn_row(struct lvj_out *o, const uint8_t *y, uint32_t ybpr, const uint8_t *c, uint32_t cbpr, uint32_t mcus,
    const struct lvj_ntab *tl, const struct lvj_ntab *tc, int32_t *pred)
{
	return jpgn_row(o, y, ybpr, c, cbpr, mcus, tl, tc, pred);
}

uint32_t lv_neon_row_pack10(uint32_t *dst, const uint8_t *src, uint32_t n, bool full);
'''),
])

edit(T + '/iokit/Kernel/arm/LavenderJpeg.cpp', [
    ('''/* the MCU rows of the part (cx, cy, w, h) in this subsampling */
''', '''/* lavender (mk_jpegneon.py): LavenderNeon.cpp; struct lvj_out and lvj_ntab are the same there */
struct lvj_ntab {
	const uint16_t *dcc, *acc;
	const uint8_t *dcs, *acs;
	const uint32_t *r;
};
extern "C" uint32_t lv_jpgn_row(struct lvj_out *o, const uint8_t *y, uint32_t ybpr, const uint8_t *c, uint32_t cbpr, uint32_t mcus,
    const struct lvj_ntab *tl, const struct lvj_ntab *tc, int32_t *pred);
static uint32_t s_jpeg_neon = 1;        /* lv_jpeg_neon */

/* the MCU rows of the part (cx, cy, w, h) in this subsampling */
'''),
    ('''		for (uint32_t mx = 0; mx < w; mx += mw) {
			/* an MCU wholly inside''', '''		uint32_t mx0 = 0;
		if (s_jpeg_neon && sub == 0 && nc == 3 && !s->video && xs == 1 && ys == 1 && ((cx | cy) & 1) == 0 && cx < s->w &&
		    my + mh <= h && cy + my + mh <= s->h) {
			/* (mk_jpegneon.py) the whole MCUs of the row */
			const struct lvj_ntab tl = { lvj_dcl_code, lvj_acl_code, lvj_dcl_size, lvj_acl_size, qrl.r };
			const struct lvj_ntab tc = { lvj_dcc_code, lvj_acc_code, lvj_dcc_size, lvj_acc_size, qrc.r };
			const uint32_t ww = w < s->w - cx ? w : s->w - cx;
			mx0 = mw * lv_jpgn_row(o, s->y + (uint64_t)(cy + my) * s->ybpr + cx, s->ybpr,
			    s->c + (uint64_t)((cy + my) >> 1) * s->cbpr + cx, s->cbpr, ww / mw, &tl, &tc, pred);
		}
		for (uint32_t mx = mx0; mx < w; mx += mw) {
			/* an MCU wholly inside'''),
    ('''	PE_parse_boot_argn("lv_jpeg_log", &s_jpeg_log, sizeof(s_jpeg_log));
''', '''	PE_parse_boot_argn("lv_jpeg_log", &s_jpeg_log, sizeof(s_jpeg_log));
	PE_parse_boot_argn("lv_jpeg_neon", &s_jpeg_neon, sizeof(s_jpeg_neon));
'''),
])
