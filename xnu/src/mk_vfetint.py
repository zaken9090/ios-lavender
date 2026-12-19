"""lavender: the hardware ISP's greys without a green tint, its colours by the whole BT.601 / BT.709 matrix.

Previews, video and the Live Photo movie were greener than the photo of the same scene (green 3 to 6 of 255 above red and
blue). Found by fitting the block's output to its own RGB planes of the same scene:

- Chroma is a x (d + k x e), d and e being the colour differences (Cb: B - G, R - G): k is relative to a. The registers held
  a x k, so the second difference counted half.
- The block drops the fraction: greys came out at Cb 127.4, Cr 127.3, which the eye sees as green. The offset is 129 now:
  off by less, to the other side.
- The colour matrix has 1/128 steps. Each weight was rounded on its own, and the three rows' sums differed by up to 1 %: a tint
  of everything grey. The diagonal takes what is left to the common sum now. The white balance gains were cut off, not rounded.

The framebuffer's own 4:2:0 to BGRA (screenshots, and the picture when the CPU composes) rounds as well: it was one level greener.

boot-arg: lv_vfe_tint=0: the hardware ISP as before.

usage: python mk_vfetint.py XNU_TREE (after mk_wide.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/bsd/dev/sweet_cam.c', [
    ('''static void
vf_convert(uint32_t full)
{
''', '''static uint32_t vf_tint = 1;                    /* lavender (mk_vfetint.py): lv_vfe_tint */

static void
vf_convert(uint32_t full)
{
	(void)PE_parse_boot_argn("lv_vfe_tint", &vf_tint, sizeof(vf_tint));
	(void)PE_parse_boot_argn("lv_vfe_dark", &vf_dark, sizeof(vf_dark));
'''),
    ('''	for (uint32_t i = 0; i < 4; i++) {
		wr(cr_vfe, 0x784 + 4 * i, 0);
	}
''', '''	wr(cr_vfe, 0x784, 0);
	wr(cr_vfe, 0x788, (0u - vf_dark) & 0xfff);
	wr(cr_vfe, 0x78c, (0u - vf_dark) & 0xfff);
	wr(cr_vfe, 0x790, 0);
'''),
    ('''static void
vf_colour(void)
{
''', '''static uint32_t vf_dark;

static void
vf_colour(void)
{
'''),
    ('''	wr(cr_vfe, 0x814, 0x00800080);
''', '''	wr(cr_vfe, 0x814, 0x00800080);
	if (vf_tint) {                          /* (mk_vfetint.py) the second weight is relative to the first; the fraction is dropped */
		wr(cr_vfe, 0x808, full ? 0x0faa0faa : 0x0fc50fc5);      /* -86, -59 */
		wr(cr_vfe, 0x810, full ? 0x0fd60fd6 : 0x0fe90fe9);      /* -42, -23 */
		wr(cr_vfe, 0x814, vf_tint == 2 ? 0x00810080 : 0x00800081);
	}
'''),
    ('''	for (unsigned i = 0; i < 3; i++) {
		for (unsigned j = 0; j < 3; j++) {
			int32_t v = (int32_t)(((int64_t)m[3 * p[i] + p[j]] * dg + 4096) >> 13);
''', '''	for (unsigned i = 0; i < 3; i++) {
		const int32_t *row = m + 3 * p[i];
		const int32_t sum = (int32_t)(((int64_t)(row[0] + row[1] + row[2]) * dg + 4096) >> 13);
		for (unsigned j = 0; j < 3; j++) {
			int32_t v = (int32_t)(((int64_t)m[3 * p[i] + p[j]] * dg + 4096) >> 13);
			if (vf_tint && i == j) {        /* (mk_vfetint.py) the row's sum stays the same for all three */
				const unsigned a = p[(j + 1) % 3], b = p[(j + 2) % 3];
				v = sum - (int32_t)(((int64_t)row[a] * dg + 4096) >> 13) - (int32_t)(((int64_t)row[b] * dg + 4096) >> 13);
			}
'''),
    ('''	uint32_t r = wr_ / 2, b = wb_ / 2;
	if (r != vf_gain_r''', '''	uint32_t r = (wr_ + (vf_tint ? 1 : 0)) / 2, b = (wb_ + (vf_tint ? 1 : 0)) / 2;
	if (r != vf_gain_r'''),
])
edit('/iokit/Kernel/arm/SweetFramebuffer.cpp', [
    ('''			R = Y + ((k[0] * U + k[1] * V) >> 8);
			G = Y - ((k[2] * U + k[3] * V) >> 8);
			B = Y + ((k[4] * U + k[5] * V) >> 8);
''', '''			R = Y + ((k[0] * U + k[1] * V + 128) >> 8);      /* (rounded: mk_vfetint.py) */
			G = Y - ((k[2] * U + k[3] * V + 128) >> 8);
			B = Y + ((k[4] * U + k[5] * V + 128) >> 8);
'''),
])
print('mk_vfetint: ok')
