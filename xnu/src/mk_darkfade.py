"""lavender: no purple in the dark tones of previews and video taken in dim light.

With a lot of gain the noise around black is larger than the light. A sample cannot go below black, the hardware ISP's colour
matrix spreads the noise among the colours and is cut off at zero again: something of red and blue is left, which the white
balance has doubled. Dark tones came out purple by 4 to 17 of 255. The block has nothing against it, and the photos' conversion
fades chroma near black already (mk_darkchroma.py).

Before the noise reduction the CPU takes chroma towards grey with the brightness of its four pixels: none left at a sixth of the
limit, all of it from the limit on. The limit goes with the whole gain (analog x digital): 32 of 255 at 8x, 96 from 32x on. Below
8x nothing is read or written.

boot-arg: lv_vfe_fade=N: percent of the limit (100; 0: off).

usage: python mk_darkfade.py XNU_TREE (after mk_vfetint.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/bsd/dev/sweet_cam.c', [('''static void
vf_colour(void)
{
''', '''/* lavender (mk_darkfade.py): the sensor's analog gain, 32 = 1x */
uint32_t lv_cam_gain32(void);
uint32_t
lv_cam_gain32(void)
{
	return cam_live_want_gain;
}

static void
vf_colour(void)
{
''')])
p = sys.argv[1] + '/iokit/Kernel/arm/LavenderNeon.cpp'
s = open(p, newline='').read()
mark = 'uint32_t lv_neon_row_pack10(uint32_t *dst, const uint8_t *src, uint32_t n, bool full);\n'
assert s.count(mark) == 1
s = s.replace(mark, '''/*
 * lavender (mk_darkfade.py): a chroma row c (w bytes, pairs) towards 128 with the mean luma of its four pixels (rows y0, y1;
 * w a multiple of 16): nothing of it left at lo, all from hi on.
 */
void lv_neon_darkfade(const uint8_t *y0, const uint8_t *y1, uint8_t *c, uint32_t w, uint32_t lo, uint32_t hi);
void
lv_neon_darkfade(const uint8_t *y0, const uint8_t *y1, uint8_t *c, uint32_t w, uint32_t lo, uint32_t hi)
{
	const uint16_t span = (uint16_t)(4 * (hi - lo)), k = (uint16_t)(32767u / span);
	const uint16x8_t l = vdupq_n_u16((uint16_t)(4 * lo)), s = vdupq_n_u16(span);
	const uint8x16_t grey = vdupq_n_u8(128);
	for (uint32_t x = 0; x < w; x += 16) {
		const uint16x8_t sum = vpadalq_u8(vpaddlq_u8(vld1q_u8(y0 + x)), vld1q_u8(y1 + x));
		const uint16x8_t d = vminq_u16(vqsubq_u16(sum, l), s);
		if (vminvq_u16(d) == span) {
			continue;                       /* bright: nothing written */
		}
		const int16x8_t f = vreinterpretq_s16_u16(vmulq_n_u16(d, k));
		const uint8x16_t v = vld1q_u8(c + x);
		const int16x8_t a = vreinterpretq_s16_u16(vsubl_u8(vget_low_u8(v), vget_low_u8(grey)));
		const int16x8_t b = vreinterpretq_s16_u16(vsubl_high_u8(v, grey));
		const int8x16_t r = vqmovn_high_s16(vqmovn_s16(vqrdmulhq_s16(a, vzip1q_s16(f, f))),
		    vqrdmulhq_s16(b, vzip2q_s16(f, f)));
		vst1q_u8(c + x, veorq_u8(vreinterpretq_u8_s8(r), grey));
	}
}

''' + mark)
open(p, 'w', newline='\n').write(s)
edit('/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''static bool
isp_vfe_fill(const uint8_t *raw,''', '''/* lavender (mk_darkfade.py): the hardware picture's dark tones lose the noise's colour. y, c: w x h, w a line's bytes */
extern "C" uint32_t lv_cam_gain32(void);
extern "C" void lv_neon_darkfade(const uint8_t *y0, const uint8_t *y1, uint8_t *c, uint32_t w, uint32_t lo, uint32_t hi);

static void
isp_darkfade(const uint8_t *y, uint8_t *c, uint32_t w, uint32_t h, bool full)
{
	static uint32_t pc = ~0u, n;
	static uint64_t took;
	if (pc == ~0u) {
		uint32_t v = 100;
		(void)PE_parse_boot_argn("lv_vfe_fade", &v, sizeof(v));
		pc = v > 200 ? 200 : v;
	}
	const uint32_t g = (uint32_t)(((uint64_t)lv_cam_gain32() * s_cam_dg) >> 8);     /* 32 = 1x */
	if (pc == 0 || g < 256) {
		return;
	}
	uint32_t hi = 32 + (MIN(g, 1024u) - 256) / 12;          /* 32 at 8x .. 96 at 32x */
	hi = hi * pc / 100;
	uint32_t lo = hi / 6;
	if (hi < lo + 8) {
		return;
	}
	if (!full) {
		lo = 16 + lo * 220 / 256;
		hi = 16 + hi * 220 / 256;
	}
	const uint64_t t0 = mach_absolute_time();
	sweet_dcache_flush((vm_offset_t)y, w * h);
	sweet_dcache_flush((vm_offset_t)c, w * h / 2);
	for (uint32_t r = 0; r + 1 < h; r += 2) {
		lv_neon_darkfade(y + (uint64_t)r * w, y + (uint64_t)(r + 1) * w, c + (uint64_t)(r / 2) * w, w, lo, hi);
	}
	sweet_dcache_flush((vm_offset_t)c, w * h / 2);
	took += mach_absolute_time() - t0;
	if (++n % 300 == 1) {
		uint64_t ns = 0;
		absolutetime_to_nanoseconds(took, &ns);
		printf("LV ISP: dark tones: frame %u, gain %u/32, chroma whole from %u on, %llu us a frame\\n", n, g, hi,
		    ns / (n == 1 ? 1 : 300) / 1000);
		took = 0;
	}
}

static bool
isp_vfe_fill(const uint8_t *raw,'''),
    ('''	const bool rot = front && s_front_rot != 0;
	/* lavender (mk_cpp.py): the noise reduction, straight''', '''	const bool rot = front && s_front_rot != 0;
	static uint64_t faded_pa;               /* (mk_darkfade.py) a frame taken twice is done once */
	static uint32_t faded_seq;
	if (faded_pa != pa || faded_seq != seq) {
		faded_pa = pa;
		faded_seq = seq;
		isp_darkfade(src, (uint8_t *)(uintptr_t)srcc, fw, sh, full);
	}
	/* lavender (mk_cpp.py): the noise reduction, straight'''),
])
print('mk_darkfade: ok')
