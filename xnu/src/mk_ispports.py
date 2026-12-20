r"""lavender: each camera of the pair has its exposure, focus and distance in the frame's metadata (patch 1555).

While both back channels run, CMCapture judges the scene by statistics per camera: they come from section 34 of the frame's metadata,
three entries of 0x1a0 bytes, one a channel, their number at +0x4e0. Without the section every value is 0: Portrait took the subject for
too close ("Move farther away") and gave neither the live effect nor a photo with depth.

The entries here are the frame's own sections 0-3 in the entry's layout (both channels are the main camera's picture, or exposed by the
same rules), and the distance: the lens moves by the reciprocal of it, so 1/m = (code - lv_af_inf) / lv_af_dpt. The two numbers are
from this module: scenes far away lock at codes about 320, 9 cm at 680.
An entry: +0 valid, +0x04 the distance (cm, 24.8) with +0xac its valid flag, +0x0c..0x24 the sensor's constants and size, +0x28 the
output's size, +0x2c gain, +0x34 exposure time (us), +0x3a exposure bias, +0x3c mean, +0x44 lux, +0x48 the focus's state, +0x4c stable,
+0x50 / +0xb0 the lens position, +0x192 the channel, +0x194 the digital gain.

usage: python mk_ispports.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:90])
    s = s.replace(a, b)


sub('''/* wide: the back camera's picture of this tick */
static void
isp_second(''', '''/* lavender (mk_ispports.py): section 34: the statistics of each camera of the pair */
static uint32_t s_af_inf = 320, s_af_dpt = 33, s_dist_fake;

/* how far the subject in focus is: cm in 24.8, at most 150 as iOS cuts it there */
static uint32_t
isp_distance(void)
{
	uint32_t code = 0;
	if (s_dist_fake != 0) {
		return s_dist_fake << 8;
	}
	if (lv_cam_live_af_info(&code) == 0 || code == 0xffffffffu || code <= s_af_inf) {
		return 150u << 8;
	}
	return MIN(25600u * s_af_dpt / (code - s_af_inf), 150u << 8);
}

static uint32_t
isp_ports_meta(uint8_t *m, uint32_t size, uint32_t end)
{
	uint32_t n = 0, o[4];
	const uint32_t at = (end + 15) & ~15u, want = 35, len = 0x4e8;
	memcpy(&n, m + 0x10, 4);
	memcpy(o, m + 0x14, sizeof(o));
	if (at + len > size || n < 4 || n > want || o[0] == 0 || o[1] == 0 || o[2] == 0 || o[3] == 0) {
		return end;
	}
	bzero(m + 0x14 + 4 * n, 4 * (want - n));
	uint8_t *e = m + at;
	bzero(e, len);
	/* section, its offset, the entry's, bytes */
	static const uint16_t map[][4] = {
		{ 0, 0x184, 0x002, 2 }, { 0, 0x168, 0x00c, 4 }, { 0, 0x15c, 0x010, 12 }, { 0, 0x2bc, 0x020, 4 }, { 0, 0x16c, 0x024, 4 },
		{ 1, 0x004, 0x028, 4 }, { 2, 0x004, 0x02c, 2 }, { 2, 0x008, 0x030, 2 }, { 2, 0x000, 0x034, 4 }, { 2, 0x01c, 0x03c, 4 },
		{ 2, 0x024, 0x044, 4 }, { 2, 0x010, 0x04c, 4 }, { 3, 0xaa8, 0x048, 4 }, { 3, 0x01a, 0x050, 2 }, { 3, 0xd3e, 0x0b0, 2 },
		{ 2, 0x1484, 0x194, 4 },
	};
	const uint32_t dist = isp_distance(), one = 1, none = 0xffffffffu, nohall = 4, two = 2;
	for (uint32_t c = 0; c < 2; c++, e += 0x1a0) {
		for (uint32_t i = 0; i < sizeof(map) / sizeof(map[0]); i++) {
			memcpy(e + map[i][2], m + o[map[i][0]] + map[i][1], map[i][3]);
		}
		const uint16_t ch = (uint16_t)c, bias = 0x100, yes = 1;
		memcpy(e + 0x000, &yes, 2);
		memcpy(e + 0x004, &dist, 4);
		memcpy(e + 0x0ac, &one, 4);
		memcpy(e + 0x03a, &bias, 2);
		memcpy(e + 0x058, &none, 4);            /* no focus region */
		memcpy(e + 0x084, &nohall, 4);          /* no Hall sensor */
		memcpy(e + 0x192, &ch, 2);
	}
	memcpy(m + at + 0x4e0, &two, 4);
	memcpy(m + 0x14 + 4 * 34, &at, 4);
	memcpy(m + 0x10, &want, 4);
	static uint32_t said;
	if (said++ % 300 == 0) {
		LOG("t=%u the pair's statistics: distance %u cm", isp_ms(), dist >> 8);
	}
	return at + len;
}

/* wide: the back camera's picture of this tick */
static void
isp_second(''')
sub('''		mlen = isp_dep_meta(m, (uint32_t)sm->allocSize, mlen);  /* (mk_ispdepth.py) */
''', '''		mlen = isp_ports_meta(m, (uint32_t)sm->allocSize, mlen);        /* (mk_ispports.py) */
		mlen = isp_dep_meta(m, (uint32_t)sm->allocSize, mlen);  /* (mk_ispdepth.py) */
''')
sub('''			    si != NULL ? si->height : 0);       /* (mk_ispmotion.py, mk_ispmeta.py) */
''', '''			    si != NULL ? si->height : 0);       /* (mk_ispmotion.py, mk_ispmeta.py) */
			if (s_isp_run == 3) {
				mlen = isp_ports_meta(m, (uint32_t)sm->allocSize, mlen);        /* (mk_ispports.py) */
			}
''')
sub('''	PE_parse_boot_argn("lv_af_lo", &s_af_lo, sizeof(s_af_lo));
''', '''	PE_parse_boot_argn("lv_af_lo", &s_af_lo, sizeof(s_af_lo));
	PE_parse_boot_argn("lv_af_inf", &s_af_inf, sizeof(s_af_inf));   /* (mk_ispports.py) */
	PE_parse_boot_argn("lv_af_dpt", &s_af_dpt, sizeof(s_af_dpt));
	PE_parse_boot_argn("lv_cam_dist", &s_dist_fake, sizeof(s_dist_fake));   /* test: always so many cm */
''')
open(p, 'w', newline='\n').write(s)
print('mk_ispports: ok')
