r"""lavender: the frame metadata has the ISP's main section, with the focus position (patch 1415).

H10ISP builds a frame's metadata dictionary from the sections of the metadata buffer; most keys come out of
section 0, and without that section they are simply left out. CMCapture's motion attachments processor (Live
Photo movie, video stabilisation) needs CurrentFocusPosition of every frame to turn the lens position into a focal
length: without the key each frame leaves the processor with -12783 and the stabiliser emits nothing.

Section 0 is there now (lv_isp_meta=0 leaves it out): zeros, and the focus position (u16 at +0xd3e) - the lens
position on the 0..255 scale H10ISP reports, lv_isp_focus (128) until the autofocus driver gives the real one.
The motion section moves behind it.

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
/* lavender (mk_ispmeta.py): section 0 of the frame metadata (H10ISP's main section: most keys of the frame's
 * metadata dictionary are read out of it) and the focus position in it */
#define ISP_SEC0_AT     0x200u
#define ISP_SEC0_LEN    0x2000u
static uint32_t s_isp_meta = 1, s_isp_focus = 128;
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
''', '''/* the frame metadata: section 0 (mk_ispmeta.py), no section 1..20 (offset 0), section 21 = the samples since the
 * last frame; returns the bytes */
static uint32_t
isp_motion_fill(uint8_t *m, uint32_t size, uint64_t now)
{
	uint32_t zero = 0, sec0 = 0, used = 64;
	if (s_isp_meta && size >= ISP_SEC0_AT + ISP_SEC0_LEN) {
		/* lavender (mk_ispmeta.py): the main section; CurrentFocusPosition is its u16 at +0xd3e */
		uint16_t focus = (uint16_t)(s_isp_focus > 255 ? 255 : s_isp_focus);
		sec0 = ISP_SEC0_AT;
		bzero(m + sec0, ISP_SEC0_LEN);
		memcpy(m + sec0 + 0xd3e, &focus, 2);
		used = sec0 + ISP_SEC0_LEN;
	}
	const uint32_t at = sec0 ? sec0 + ISP_SEC0_LEN : 0x200, nsec = 22;
	if (!s_isp_motion || size < at + 8) {
		uint32_t one = 1;
		memcpy(m + 0x10, &one, 4);
		memcpy(m + 0x14, &sec0, 4);
		return used;
	}
	memcpy(m + 0x10, &nsec, 4);
	bzero(m + 0x14, 4 * nsec);
	memcpy(m + 0x14, &sec0, 4);
	memcpy(m + 0x14 + 4 * 21, &at, 4);
''')

sub('''	PE_parse_boot_argn("lv_isp_motion", &s_isp_motion, sizeof(s_isp_motion));        /* (mk_ispmotion.py) */
''', '''	PE_parse_boot_argn("lv_isp_motion", &s_isp_motion, sizeof(s_isp_motion));        /* (mk_ispmotion.py) */
	PE_parse_boot_argn("lv_isp_meta", &s_isp_meta, sizeof(s_isp_meta));              /* (mk_ispmeta.py) */
	PE_parse_boot_argn("lv_isp_focus", &s_isp_focus, sizeof(s_isp_focus));
''')

open(path, 'w', newline='\n').write(s)
print('mk_ispmeta: ok')
