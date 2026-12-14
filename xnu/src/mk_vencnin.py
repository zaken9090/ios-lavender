r"""lavender: more than one picture in the encoder at a time (patch 1454).

The firmware asks for one input buffer (min 1, actual 1) and was given exactly one: AppleAVE's next frame waited in
ve_frame until Venus handed the previous input back (EBD), so each frame's copy into Venus's layout (2-3 ms at
1080p) and the interrupt round trips came on top of the encoding (~28 ms a 1080p HEVC frame at 300 MHz; runs
hf1214a-h: "call 17 ms with 1 in flight"). With lv_venc_nin=N (default 2, at most VE_NIN 4) the firmware is told
N inputs and N buffers are made: the next picture is copied and queued while Venus still encodes the last one.

usage: python mk_vencnin.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderVenus.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:80], s.count(old))
    s = s.replace(old, new)


sub('''	cin = MAX(MAX(rin->cactual, rin->cmin), 1u);
	e->nin = MIN(cin, (uint32_t)VE_NIN);''', '''	cin = MAX(MAX(rin->cactual, rin->cmin), 1u);
	/* lavender (mk_vencnin.py): lv_venc_nin inputs at least, so a picture is copied while the last is encoded */
	cin = MIN(MAX(cin, s_ve_nin), (uint32_t)VE_NIN);
	e->nin = MIN(cin, (uint32_t)VE_NIN);''')
sub('''	PE_parse_boot_argn("lv_venc_log", &s_ve_log, sizeof(s_ve_log));''',
    '''	PE_parse_boot_argn("lv_venc_log", &s_ve_log, sizeof(s_ve_log));
	PE_parse_boot_argn("lv_venc_nin", &s_ve_nin, sizeof(s_ve_nin));     /* lavender (mk_vencnin.py) */''')
sub('''struct vesess {''', '''static uint32_t s_ve_nin = 2;           /* lavender (mk_vencnin.py): inputs at least (lv_venc_nin) */

struct vesess {''')
open(p, 'w', newline='').write(s)
print('ok')
