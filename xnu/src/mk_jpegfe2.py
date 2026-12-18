"""lavender: DIAG - the full-size colour check and a candidate list for the fetch word (patch 1512).

The bit scan (1511, run jh1218b): flipping bit 0 gives the source's Cb/Cr means, bits 1/2/4/6 keep them
exchanged, bits 3/5/7 are not told apart by means of a grey scene, bit 8 and up stop the block - and after the
first stop no encode finished again (a reset did not bring it back). Now:
- the check decodes the block's JPEG at full size and logs the mean absolute difference of Y, Cb and Cr from the
  source (a swap of neighbouring bytes inside a plane shows there, not in the means);
- lv_jpeg_hw_scan=1 tries only xor 0, 0x1, 0x8, 0x20, 0x80 in turn;
- after a timeout the block is not used again until the next boot (lv_jpeg_hw back to 0).

usage: python mk_jpegfe2.py XNU_TREE   (after mk_jpegfescan.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


J = f'{tree}/iokit/Kernel/arm/LavenderJpeg.cpp'
s = open(J, newline='').read()
a = s.index('static void\nlvj_hw_check(')
b = s.index('static bool\nlvj_hw(')
s = s[:a] + '''static void
lvj_hw_check(const struct lvj_out *o, const struct lvj_src *src, uint32_t w, uint32_t h, uint32_t n)
{
	w &= ~1u;
	h &= ~1u;
	uint32_t ysz = w * h, csz = w * (h / 2);
	uint8_t *buf = (uint8_t *)IOMalloc(ysz + csz);
	if (buf == NULL) {
		return;
	}
	struct lvj_dst d = { buf, buf + ysz, w, w, 2, 2, 0, 0, w, h, 0, 0, w, h, 0 };
	int r = lvj_decode(&s_jhw_dec, o->p, o->n, &d, 0);
	uint64_t ey = 0, ecb = 0, ecr = 0, xcb = 0, xcr = 0;
	for (uint32_t yy = 0; yy < h; yy++) {
		const uint8_t *s0 = src->y + (uint64_t)yy * src->ybpr, *d0 = buf + (uint64_t)yy * w;
		for (uint32_t xx = 0; xx < w; xx++) {
			int dv = (int)s0[xx] - (int)d0[xx];
			ey += (uint32_t)(dv < 0 ? -dv : dv);
		}
	}
	for (uint32_t yy = 0; yy < h / 2; yy++) {
		const uint8_t *s0 = src->c + (uint64_t)yy * src->cbpr, *d0 = buf + ysz + (uint64_t)yy * w;
		for (uint32_t xx = 0; xx < w; xx += 2) {
			int a0 = (int)s0[xx] - (int)d0[xx], a1 = (int)s0[xx + 1] - (int)d0[xx + 1];
			int b0 = (int)s0[xx] - (int)d0[xx + 1], b1 = (int)s0[xx + 1] - (int)d0[xx];
			ecb += (uint32_t)(a0 < 0 ? -a0 : a0);
			ecr += (uint32_t)(a1 < 0 ? -a1 : a1);
			xcb += (uint32_t)(b0 < 0 ? -b0 : b0);
			xcr += (uint32_t)(b1 < 0 ? -b1 : b1);
		}
	}
	uint64_t nc = (uint64_t)(w / 2) * (h / 2);
	LOG("hw check %u: decode %d, mean |diff| x100: Y %llu Cb %llu Cr %llu (exchanged Cb %llu Cr %llu), fe xor %#x", n, r,
	    ey * 100 / ysz, ecb * 100 / nc, ecr * 100 / nc, xcb * 100 / nc, xcr * 100 / nc, lv_jpeg_hw_fe_xor);
	IOFree(buf, ysz + csz);
}

''' + s[b:]
open(J, 'w', newline='\n').write(s)
patch(J, '''	if (s_jhw_scan) {
		lv_jpeg_hw_fe_xor = 1u << (n % 32);
	}''', '''	if (s_jhw_scan) {
		static const uint32_t try_xor[5] = { 0, 0x1, 0x8, 0x20, 0x80 };
		lv_jpeg_hw_fe_xor = try_xor[n % 5];
	}''')
patch(J, '''	if (r != 0) {
		if (r != -1 && (s_jhw_scan || s_jhw_fail++ < 10)) {''', '''	if (r == -3) {
		s_jpeg_hw = 0;                          /* (mk_jpegfe2.py) a stopped block stays stopped: not again this boot */
	}
	if (r != 0) {
		if (r != -1 && (s_jhw_scan || s_jhw_fail++ < 10)) {''')
print('ok')
