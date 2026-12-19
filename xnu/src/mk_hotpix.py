"""lavender: hot pixels.

The sensors' own correction leaves about 300 samples of the 3 million that are too bright at 16x analog gain, and 8x of digital
gain makes coloured dots of them. Previews and videos: VFE0's defect module (LENS bit 6), which compares a sample with the ones
around it; it wants the ratios of the colours, which are the white balance's gains. Photos, converted on the CPU: a sample
more than 40 of 1023 above both neighbours of its colour in the line takes the brighter one's value, from 8x of analog gain
on; below that the dots are not visible, and thin lines stay whole.

lv_hotpix=0: off. usage: python mk_hotpix.py XNU_TREE (after mk_vfgamma.py)
"""
import sys

root = sys.argv[1]


def edit(path, subs):
    p = root + '/' + path
    s = open(p, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (path, s.count(old), old[:90])
        s = s.replace(old, new)
    open(p, 'w', newline='\n').write(s)


edit('bsd/dev/sweet_cam.c', [
    ('''static void
vf_colour(void)
{
	const uint32_t gb = vf_gain_b << 16 | vf_gain_g;
''', '''static uint32_t vf_hot = ~0u;           /* lavender (mk_hotpix.py) */

static bool
vf_hot_on(void)
{
	if (vf_hot == ~0u) {
		vf_hot = 1;
		(void)PE_parse_boot_argn("lv_hotpix", &vf_hot, sizeof(vf_hot));
	}
	return vf_hot != 0;
}

/* how far a raw sample may stand out for the photos' conversion; 0: no look */
uint32_t lv_cam_hot(void);
uint32_t
lv_cam_hot(void)
{
	return vf_hot_on() && cam_live_want_gain >= 0x100 ? 40 : 0;
}

static void
vf_colour(void)
{
	const uint32_t gb = vf_gain_b << 16 | vf_gain_g;
	if (vf_hot_on() && vf_gain_g != 0 && vf_gain_r != 0 && vf_gain_b != 0) {        /* (mk_hotpix.py) the ratios, Q12 */
		wr(cr_vfe, 0x5c4, 0x384);
		wr(cr_vfe, 0x5c8, vf_gain_r * 4096 / vf_gain_g);
		wr(cr_vfe, 0x5cc, vf_gain_b * 4096 / vf_gain_g);
		wr(cr_vfe, 0x5d0, vf_gain_g * 4096 / vf_gain_r);
		wr(cr_vfe, 0x5d4, vf_gain_g * 4096 / vf_gain_b);
		wr(cr_vfe, 0x5d8, 0x01000100);
		wr(cr_vfe, 0x5dc, 0x01002040);
	}
'''),
    ('vf_lsc(true) ? 0x706 : 0x606);', '(vf_lsc(true) ? 0x706 : 0x606) | (vf_hot_on() ? 0x40 : 0));'),
])
edit('iokit/Kernel/arm/LavenderIspNeon.h', [
    ('	const uint16_t *lsc;  ', '	uint32_t hot;                           /* (mk_hotpix.py) a sample this far above both its neighbours is no light; 0: no look */\n	const uint16_t *lsc;  '),
    ('	uint32x4_t gs = vdupq_n_u32(0);\n	uint8_t tail[32];\n', '''	uint32x4_t gs = vdupq_n_u32(0);
	uint8_t tail[32];
	const uint16x8_t far = vdupq_n_u16((uint16_t)j->hot);
	uint16x8_t last = vdupq_n_u16(1023);    /* (the first two samples are not looked at) */
'''),
    ('p1 = vqsubq_u16(ispn_unp8(q + 10, &un), black);\n', '''p1 = vqsubq_u16(ispn_unp8(q + 10, &un), black);
		if (j->hot != 0) {                      /* (mk_hotpix.py) */
			const uint16x8_t next = x + 16 < n ? vqsubq_u16(ispn_unp8(s + 20, &un), black) : vdupq_n_u16(1023);
			const uint16x8_t m0 = vmaxq_u16(vextq_u16(last, p0, 6), vextq_u16(p0, p1, 2));
			const uint16x8_t m1 = vmaxq_u16(vextq_u16(p0, p1, 6), vextq_u16(p1, next, 2));
			last = p1;
			p0 = vbslq_u16(vcgtq_u16(p0, vaddq_u16(m0, far)), m0, p0);
			p1 = vbslq_u16(vcgtq_u16(p1, vaddq_u16(m1, far)), m1, p1);
		}
'''),
    ('		const uint16x8_t p0 = vqsubq_u16(ispn_unp8(q, &un), black)', '		uint16x8_t p0 = vqsubq_u16(ispn_unp8(q, &un), black)'),
])
edit('iokit/Kernel/arm/LavenderNeon.cpp', [
    ('	j->lsc = lv_cam_lsc(front);', '	j->hot = lv_cam_hot();                  /* (mk_hotpix.py) */\n	j->lsc = lv_cam_lsc(front);'),
    ('const uint16_t *lv_cam_lsc(unsigned front);             /* lavender (mk_lsc.py) */\n',
     'const uint16_t *lv_cam_lsc(unsigned front);             /* lavender (mk_lsc.py) */\nuint32_t lv_cam_hot(void);                              /* (mk_hotpix.py) */\n'),
])
print("ok")
