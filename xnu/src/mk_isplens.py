"""lavender: each frame of the pair says what its lens is (patch 1559).

For a portrait photo iOS compares the two cameras' pictures itself, and first computes where a point of one is in the other: from the
focal length, the optical centre and the distortion in each frame's metadata. Without them it gave up at once, the photo's depth was
"low quality" and nothing was blurred. Both pictures have the main camera's geometry here (patch 1553: the second one is fitted to it):
the telephoto is its middle half. So the same lens, twice as long for the telephoto, the centre in the middle, no distortion.

Focal lengths in millimetres (16.16) are for the pixel sizes of the model's own cameras, as iOS knows them (1.22 and 1 micrometre):
the main camera's is 2986 pixels of a picture 4032 wide (1.6 micrometres, 4.74 mm). lv_cam_fpx changes that number.
Section 0: +0x260 the pinhole focal length (valid: +0x2f4), +0x20c, +0x210 the same two of the lens and +0x218 the distortion's
factor (valid: +0x27c, with the lens position +0x204 and the distance +0x208). Section 30: +0x0c the rectangle of the picture, +0x20, +0x4c the optical centre and the distortion's.

usage: python mk_isplens.py XNU_TREE   (after mk_ispports.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:90])
    s = s.replace(a, b)


sub('''static uint32_t
isp_ports_meta(uint8_t *m, uint32_t size, uint32_t end)
{
''', '''/* lavender (mk_isplens.py): the frame's lens: in section 0, and section 30 */
static uint32_t s_cam_fpx = 2986;

static uint32_t
isp_lens_meta(uint8_t *m, uint32_t size, uint32_t end)
{
	uint32_t n = 0, zero = 0;
	uint16_t ch = 0, dim[2];
	const uint32_t at = (end + 15) & ~15u, want = 31, len = 0x60;
	memcpy(&n, m + 0x10, 4);
	memcpy(&zero, m + 0x14, 4);
	if (s_cam_fpx == 0 || at + len > size || n < 1 || n > want || zero == 0) {
		return end;
	}
	uint8_t *f = m + zero;
	memcpy(&ch, f + 0x1ca, 2);
	memcpy(dim, f + 0x2bc, 4);
	if (ch > 1 || dim[0] == 0 || dim[0] > 4096 || dim[1] == 0 || dim[1] > 4096) {
		return end;
	}
	/* pixels times the pixel's nanometres: 1e-6 mm */
	const uint32_t mm = (uint32_t)(((uint64_t)s_cam_fpx * (ch == 1 ? 2 * 1000 : 1220) << 16) / 1000000), one = 0x10000, yes = 1;
	memcpy(f + 0x260, &mm, 4);
	f[0x2f4] = 1;
	memcpy(f + 0x20c, &mm, 4);
	memcpy(f + 0x210, &mm, 4);
	memcpy(f + 0x218, &one, 4);
	memcpy(f + 0x27c, &yes, 4);
	const uint32_t lens = MIN(s_isp_focus, 255u) << 8, dist = isp_distance();       /* (the same flag lets these through) */
	memcpy(f + 0x204, &lens, 4);
	memcpy(f + 0x208, &dist, 4);
	bzero(m + 0x14 + 4 * n, 4 * (want - n));
	uint8_t *e = m + at;
	bzero(e, len);
	memcpy(e + 0x10, dim, 4);
	const uint32_t mid[2] = { (dim[0] - 1u) * 500000u, (dim[1] - 1u) * 500000u };
	memcpy(e + 0x20, mid, 8);
	memcpy(e + 0x4c, mid, 8);
	memcpy(m + 0x14 + 4 * 30, &at, 4);
	memcpy(m + 0x10, &want, 4);
	return at + len;
}

static uint32_t
isp_ports_meta(uint8_t *m, uint32_t size, uint32_t end)
{
	end = isp_lens_meta(m, size, end);
''')
sub('''	PE_parse_boot_argn("lv_af_inf", &s_af_inf, sizeof(s_af_inf));   /* (mk_ispports.py) */
''', '''	PE_parse_boot_argn("lv_af_inf", &s_af_inf, sizeof(s_af_inf));   /* (mk_ispports.py) */
	PE_parse_boot_argn("lv_cam_fpx", &s_cam_fpx, sizeof(s_cam_fpx));        /* (mk_isplens.py) */
''')
# a photo's own metadata (mk_ispstillmeta.py)
sub('''static void
isp_still(const struct isp_buf *bi, const struct isp_buf *bm)
{
''', '''static uint32_t isp_lens_meta(uint8_t *m, uint32_t size, uint32_t end);

static void
isp_still(const struct isp_buf *bi, const struct isp_buf *bm)
{
''')
sub('''			m[offs[0] + 0x2a] = 1;
		}
		sweet_dcache_flush((vm_offset_t)m, end);
''', '''			m[offs[0] + 0x2a] = 1;
		}
		if (s_isp_run == 3 && offs[0] != 0) {
			end = isp_lens_meta(m, (uint32_t)sm->allocSize, end);   /* (mk_isplens.py) */
		}
		sweet_dcache_flush((vm_offset_t)m, end);
''')
open(p, 'w', newline='\n').write(s)
