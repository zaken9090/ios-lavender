r"""lavender: Slo-mo at 60 real frames a second by default, Venus at 400 MHz for it (patch 1455).

1451 ran the S5KGM1 at Slo-mo's asked rate but was off by default: the encoder took ~28 1080p frames a second at
300 MHz. With two pictures in Venus (1454) and the core clock at 400 MHz (GPLL0 / 1.5) a frame takes 17-18 ms in
Venus instead of 21-26 (runs vc1215a/b: 352 frames in a 7 s recording against 301, no errors); 600 MHz (GPLL0 / 1,
above Linux's 518 MHz top level) reset the phone during the first recording (run vc1215c). CX already sits at the
RPM's 848 mV ceiling with the display on: no further vote.

  - the core clock gets a third step: an encode load above lv_venus_enc_px2 (default 100 Mpx/s: more than 1080p
    at 30 frames/s plus a second session) runs at lv_venus_rcg_top (default 0x502 = 400 MHz; 0 = never);
  - lv_cam_hfr defaults to 1 with lv_cam_hfr_max 60: Slo-mo gets the sensor's 60 frames/s mode (the CPU
    conversion keeps up at 60, not at 120), other modes stay at 30. lv_cam_hfr=0: 30 as before.

usage: python mk_venustop.py XNU_TREE
"""
import sys

tree = sys.argv[1]
S = {}


def load(p):
    S[p] = open(f'{tree}/{p}', newline='').read()


def sub(p, old, new):
    assert S[p].count(old) == 1, (p, old[:80], S[p].count(old))
    S[p] = S[p].replace(old, new)


ven = 'iokit/Kernel/arm/LavenderVenus.cpp'
cam = 'bsd/dev/sweet_cam.c'
load(ven)
load(cam)

sub(ven, '''static uint32_t s_rcg_hi = 0x503;       /* lv_venus_rcg_hi: GPLL0 / 2 = 300 MHz for encoding; 0 = never raise */''',
    '''static uint32_t s_rcg_hi = 0x503;       /* lv_venus_rcg_hi: GPLL0 / 2 = 300 MHz for encoding; 0 = never raise */
static uint32_t s_rcg_top = 0x502;      /* lavender (mk_venustop.py) lv_venus_rcg_top: GPLL0 / 1.5 = 400 MHz, Slo-mo */''')
sub(ven, '''	PE_parse_boot_argn("lv_venus_rcg_hi", &s_rcg_hi, sizeof(s_rcg_hi));''',
    '''	PE_parse_boot_argn("lv_venus_rcg_hi", &s_rcg_hi, sizeof(s_rcg_hi));
	PE_parse_boot_argn("lv_venus_rcg_top", &s_rcg_top, sizeof(s_rcg_top));      /* (mk_venustop.py) */''')
sub(ven, '''	static uint32_t lim = 24000000;         /* lv_venus_enc_px: pixels a second the low clock takes */
	static bool read;
	if (!read) {
		read = true;
		PE_parse_boot_argn("lv_venus_enc_px", &lim, sizeof(lim));
	}''', '''	static uint32_t lim = 24000000;         /* lv_venus_enc_px: pixels a second the low clock takes */
	static uint32_t lim2 = 100000000;       /* (mk_venustop.py) lv_venus_enc_px2: and the 300 MHz one */
	static bool read;
	if (!read) {
		read = true;
		PE_parse_boot_argn("lv_venus_enc_px", &lim, sizeof(lim));
		PE_parse_boot_argn("lv_venus_enc_px2", &lim2, sizeof(lim2));
	}''')
sub(ven, '''	bool hi = s_rcg_hi != 0 && px > lim;
	char why[64];
	snprintf(why, sizeof(why), "encode load %llu px/s", px);
	core_clock(hi ? s_rcg_hi : s_rcg_lo, why);''', '''	bool hi = s_rcg_hi != 0 && px > lim;
	bool top = hi && s_rcg_top != 0 && px > lim2;
	char why[64];
	snprintf(why, sizeof(why), "encode load %llu px/s", px);
	core_clock(top ? s_rcg_top : hi ? s_rcg_hi : s_rcg_lo, why);''')

sub(cam, '''	uint32_t on = 0, max = 120;''', '''	uint32_t on = 1, max = 60;              /* lavender (mk_venustop.py): on, 60 (was off, 120) */''')

for p in S:
    open(f'{tree}/{p}', 'w', newline='').write(S[p])
print('ok')
