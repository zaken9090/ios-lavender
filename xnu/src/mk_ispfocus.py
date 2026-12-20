"""lavender: iOS gets the focus region of every frame (patch 1557).

Portrait takes the distance in focus from the depth map inside the focus region of the frame's metadata (AppleCVAPhoto, "Focus
region not present" otherwise). Ours said there was none, so the whole map counted, its commonest distance, the background, was in
focus and nothing was blurred. The AF section's region is the middle of the box around iOS's own focus windows now, at most 0.3 of
the picture wide and high (iOS's default windows are a grid over most of it); without windows the middle of the picture.

usage: python mk_ispfocus.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''static void isp_put16(uint8_t *b, uint32_t len, uint32_t off, uint16_t v);
extern''', '''static void isp_put16(uint8_t *b, uint32_t len, uint32_t off, uint16_t v);
static bool isp_af_box(uint32_t *b);    /* (mk_afzoom.py) */
extern''')
sub('''			isp_put32(b, len, 0xd20, 0xffffffff);
''', '''			/* lavender (mk_ispfocus.py): the focus region: its type, then x, y, width, height of 1000 */
			uint32_t f[4] = { 0, 0, 1000, 1000 };
			(void)isp_af_box(f);
			for (uint32_t i = 0; i < 2; i++) {
				const uint32_t side = f[2 + i] < 300 ? f[2 + i] : 300;
				isp_put16(b, len, 0xd24 + 2 * i, (uint16_t)(f[i] + (f[2 + i] - side) / 2));
				isp_put16(b, len, 0xd28 + 2 * i, (uint16_t)side);
			}
			isp_put32(b, len, 0xd20, 0);
''')
open(p, 'w', newline='\n').write(s)
