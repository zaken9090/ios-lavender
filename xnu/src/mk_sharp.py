"""lavender: sharpness from the CPP, for every picture that goes through it (previews, videos, photos).

The block that follows the noise reduction adds a high pass of luma to it: coefficients of a 9 x 9 kernel (an eighth of it,
from the corner to the centre), one gain table for what gets lighter and one for what gets darker, both over the brightness
around the sample, which a second kernel gives. The kernel here is the sample minus its Gaussian surroundings (sigma 1.2).

lv_sharp: per cent, default 100 (a gain of 0.75), 0: off. Full up to a total gain of 4x, then less, none from 64x: only
noise is left to sharpen there. In the darkest tones it starts from nothing for the same reason.

usage: python mk_sharp.py XNU_TREE (after mk_awbdark.py)
"""
import math
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


def mult(y, x):
    return 1 if x == 0 and y == 0 else 4 if x == 0 or y == 0 or x == y else 8


order = [(y, x) for y in range(4, -1, -1) for x in range(y, -1, -1)]
g = {q: math.exp(-(q[0] ** 2 + q[1] ** 2) / (2 * 1.2 ** 2)) for q in order}
total = sum(mult(*q) * g[q] for q in order)
high = [-round(1024 * g[q] / total) for q in order]
high[-1] = -sum(mult(*q) * v for q, v in list(zip(order, high))[:-1])
tri = [1, 2, 3, 4]                              # a triangle 7 x 7, the sum 1024
low = [4 * tri[3 - y] * tri[3 - x] if y < 4 and x < 4 else 0 for y, x in order]
assert sum(mult(*q) * v for q, v in zip(order, low)) == 1024
rows = lambda v: ', '.join(str(x) for x in v)

sub('''#define CP_STRIPES      12
''', '''/*
 * lavender (mk_sharp.py): the sharpening's words: gain 0..64 (32: 1.0) of the high pass
 */
static void
cp_sharp(uint32_t *m, uint32_t gain)
{
	static const int16_t high[16] = { ''' + rows(high) + ''', 0 };
	static const int16_t low[16] = { ''' + rows(low) + ''', 0 };
	for (uint32_t i = 0; i < 64; i++) {             /* by brightness: nothing at black, whole from 32 of 255 on */
		uint32_t w = 0;
		for (uint32_t k = 0; k < 4; k++) {
			w |= gain * MIN(4 * i + k, 32) / 32 << (8 * k);
		}
		m[139 + i] = w;                         /* lighter */
		m[331 + i] = w;                         /* darker */
	}
	m[636] = 0x00ff0050;
	m[637] = 0x00800005;
	m[638] = 64;
	m[639] = 96;
	m[640] = 0x31e8;                                /* on */
	for (uint32_t i = 0; i < 8; i++) {
		m[671 + i] = ((uint32_t)low[2 * i] & 0xfff) | ((uint32_t)low[2 * i + 1] & 0xfff) << 16;
		m[679 + i] = ((uint32_t)high[2 * i] & 0xfff) | ((uint32_t)high[2 * i + 1] & 0xfff) << 16;
	}
	for (uint32_t i = 706; i < 709; i++) {
		m[i] = 0x100;
		m[i + 6] = 2;
	}
}

static uint32_t cp_gain;                /* the sharpening of the frame that is put together */

#define CP_STRIPES      12
''')
sub('''	cp_nr(m + 395, wy, ky);
''', '''	cp_nr(m + 395, wy, ky);
	if (cp_gain != 0) {
		cp_sharp(m, cp_gain);           /* (mk_sharp.py) */
	}
''')
sub('''		const uint32_t n = cp_packet(pl, st, W, H, wy, wc, cp_wy, cp_wc);
''', '''		static uint32_t sharp = ~0u;            /* (mk_sharp.py) */
		if (sharp == ~0u) {
			sharp = 100;
			(void)PE_parse_boot_argn("lv_sharp", &sharp, sizeof(sharp));
			sharp = MIN(sharp, 250);
		}
		/* g: 16 x the root of the total gain: 32 at 4x, 128 at 64x */
		cp_gain = g >= 128 ? 0 : 24 * sharp / 100 * (g <= 32 ? 96 : 128 - g) / 96;
		const uint32_t n = cp_packet(pl, st, W, H, wy, wc, cp_wy, cp_wc);
''')
open(p, 'w', newline='\n').write(s)
print("ok", high, low)
