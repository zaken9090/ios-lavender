"""lavender: DIAG - lv_jpeg_hw_scan=1 tries each bit of the fetch engine word, one per encode (patch 1511).

1510 encodes with the stock fetch word, which was set for CrCb input; ours is CbCr and the check shows Cb and
Cr exchanged. With lv_jpeg_hw_scan=1 encode k flips bit (k % 32) of the word and the check line names it.
Temporary: removed once the order bit is known.

usage: python mk_jpegfescan.py XNU_TREE   (after mk_jpeghw.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


C = f'{tree}/bsd/dev/sweet_cam.c'
J = f'{tree}/iokit/Kernel/arm/LavenderJpeg.cpp'
patch(C, '''static bool cj_smmu_ok, cj_rcg_ok;''', '''static bool cj_smmu_ok, cj_rcg_ok;
uint32_t lv_jpeg_hw_fe_xor;             /* (mk_jpegfescan.py) */''')
patch(C, '''		wr(e, 0x024, fe);''', '''		wr(e, 0x024, fe ^ lv_jpeg_hw_fe_xor);''')
patch(J, '''static uint32_t s_jhw_ok, s_jhw_fail;''', '''static uint32_t s_jhw_ok, s_jhw_fail;
static uint32_t s_jhw_scan;             /* (mk_jpegfescan.py) lv_jpeg_hw_scan */
extern "C" uint32_t lv_jpeg_hw_fe_xor;''')
patch(J, '''	const uint8_t *hb = NULL;
	uint32_t hn = 0, us = 0;''', '''	const uint8_t *hb = NULL;
	uint32_t hn = 0, us = 0;
	if (s_jhw_scan) {
		lv_jpeg_hw_fe_xor = 1u << (n % 32);
	}''')
patch(J, '''		if (r != -1 && s_jhw_fail++ < 10) {
			LOG("hw encode %u: error %d in %u us: the NEON encoder", n, r, us);''', '''		if (r != -1 && (s_jhw_scan || s_jhw_fail++ < 10)) {
			LOG("hw encode %u: error %d in %u us (fe xor %#x): the NEON encoder", n, r, us, lv_jpeg_hw_fe_xor);''')
patch(J, '''		LOG("hw check %u: decode %d, mean Y %llu/%llu Cb %llu/%llu Cr %llu/%llu (source/JPEG)", n, r, sy / ny, dy / ny,
		    scb / nc, dcb / nc, scr / nc, dcr / nc);''', '''		LOG("hw check %u: decode %d, mean Y %llu/%llu Cb %llu/%llu Cr %llu/%llu (source/JPEG), fe xor %#x", n, r, sy / ny,
		    dy / ny, scb / nc, dcb / nc, scr / nc, dcr / nc, lv_jpeg_hw_fe_xor);''')
patch(J, '''	if (s_jhw_ok++ < s_jpeg_log) {''', '''	if (s_jhw_ok++ < s_jpeg_log || s_jhw_scan) {''')
patch(J, '''	PE_parse_boot_argn("lv_jpeg_hw", &s_jpeg_hw, sizeof(s_jpeg_hw));''', '''	PE_parse_boot_argn("lv_jpeg_hw", &s_jpeg_hw, sizeof(s_jpeg_hw));
	PE_parse_boot_argn("lv_jpeg_hw_scan", &s_jhw_scan, sizeof(s_jhw_scan));''')
print('ok')
