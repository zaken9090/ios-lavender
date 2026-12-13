r"""lavender: the frame metadata has the ISP's focus section, with the focus position (patch 1415).

H10ISP builds a frame's metadata dictionary from the sections of the metadata buffer, key by key for the keys
the capture stack asked for; a key whose section is absent is simply left out. CMCapture's motion attachments
processor (Live Photo movie, video stabilisation) needs CurrentFocusPosition of every frame to turn the lens
position into a focal length: without the key each frame leaves the processor with -12783 and the stabiliser
emits nothing. H10ISP reads that key from section 3 (u16 at +0xd3e).

lv_isp_meta is a mask of the sections the kernel adds: bit 1 (default) section 3, the autofocus section - a lens
that stands still in focus, no face, no focus region, and the lens position on the 0..255 scale H10ISP reports,
lv_isp_focus (128) until the autofocus driver gives the real one; bit 0 section 0, the main section (most other keys), all zeros - off until its fields are filled with real
values (a zero gain or noise figure is worse than a missing key). The motion section moves behind them.

usage: python mk_ispmeta.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old[:60])
    s = s.replace(old, new)


sub('''static uint32_t s_isp_motion = 1, s_isp_gyro_hz = 100;
''', '''static uint32_t s_isp_motion = 1, s_isp_gyro_hz = 100;
/* lavender (mk_ispmeta.py): sections 0 (H10ISP's main section) and 3 (focus) of the frame metadata; lv_isp_meta
 * is the mask of the ones added (bit 0 section 0, bit 1 section 3) */
#define ISP_SEC_AT      0x200u
#define ISP_SEC_LEN     0x2000u
static uint32_t s_isp_meta = 2, s_isp_focus = 128;
''')

sub('''/* the frame metadata: no section 0..20 (offset 0), section 21 = the samples since the last frame; returns the bytes */
static uint32_t
isp_motion_fill(uint8_t *m, uint32_t size, uint64_t now)
{
	uint32_t zero = 0;
	if (!s_isp_motion || size < 0x208) {
		uint32_t one = 1;
		memcpy(m + 0x10, &one, 4);
		memcpy(m + 0x14, &zero, 4);
		return 64;
	}
	const uint32_t at = 0x200, nsec = 22;
	memcpy(m + 0x10, &nsec, 4);
	bzero(m + 0x14, 4 * nsec);
	memcpy(m + 0x14 + 4 * 21, &at, 4);
''', '''/* the frame metadata: sections 0 and 3 (mk_ispmeta.py), section 21 = the samples since the last frame; the
 * others are absent (offset 0); returns the bytes */
static uint32_t
isp_motion_fill(uint8_t *m, uint32_t size, uint64_t now)
{
	uint32_t zero = 0, sec0 = 0, sec3 = 0, used = 64, at = ISP_SEC_AT;
	const uint32_t nsec = 22;
	/* lavender (mk_ispmeta.py) */
	if ((s_isp_meta & 1) && size >= at + ISP_SEC_LEN) {
		sec0 = at;
		bzero(m + sec0, ISP_SEC_LEN);
		used = at += ISP_SEC_LEN;
	}
	if ((s_isp_meta & 2) && size >= at + ISP_SEC_LEN) {
		/* section 3, autofocus: a lens that stands still and is in focus. +0x18 stable, +0x1a and +0xd3e the lens
		 * position (CurrentFocusPosition is the second), +0x9c no face rectangle, +0xaa2 the statistics are new
		 * (with state 0 at +0xaa8: "focused"), +0xd20 no focus region, +0xd3c the block is valid */
		uint16_t focus = (uint16_t)(s_isp_focus > 255 ? 255 : s_isp_focus), one = 1;
		uint32_t noface = 0xffff, noregion = 0xffffffff;
		sec3 = at;
		bzero(m + sec3, ISP_SEC_LEN);
		memcpy(m + sec3 + 0x18, &one, 2);
		memcpy(m + sec3 + 0x1a, &focus, 2);
		memcpy(m + sec3 + 0x9c, &noface, 4);
		memcpy(m + sec3 + 0xaa2, &one, 2);
		memcpy(m + sec3 + 0xd20, &noregion, 4);
		memcpy(m + sec3 + 0xd3c, &one, 2);
		memcpy(m + sec3 + 0xd3e, &focus, 2);
		used = at += ISP_SEC_LEN;
	}
	if (!s_isp_motion || size < at + 8) {
		uint32_t four = 4;
		memcpy(m + 0x10, &four, 4);
		bzero(m + 0x14, 4 * 4);
		memcpy(m + 0x14, &sec0, 4);
		memcpy(m + 0x14 + 4 * 3, &sec3, 4);
		return used;
	}
	memcpy(m + 0x10, &nsec, 4);
	bzero(m + 0x14, 4 * nsec);
	memcpy(m + 0x14, &sec0, 4);
	memcpy(m + 0x14 + 4 * 3, &sec3, 4);
	memcpy(m + 0x14 + 4 * 21, &at, 4);
''')

sub('''	PE_parse_boot_argn("lv_isp_motion", &s_isp_motion, sizeof(s_isp_motion));        /* (mk_ispmotion.py) */
''', '''	PE_parse_boot_argn("lv_isp_motion", &s_isp_motion, sizeof(s_isp_motion));        /* (mk_ispmotion.py) */
	PE_parse_boot_argn("lv_isp_meta", &s_isp_meta, sizeof(s_isp_meta));              /* (mk_ispmeta.py) */
	PE_parse_boot_argn("lv_isp_focus", &s_isp_focus, sizeof(s_isp_focus));
''')

open(path, 'w', newline='\n').write(s)
print('mk_ispmeta: ok')
