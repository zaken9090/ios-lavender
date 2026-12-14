r"""lavender: the camera is on by default (patch 1442).

The camera worked only with test boot-args: lv_isp=1 (the AppleH10CamIn service) and lv_isp_platform=0xa0 (the H10ISP
platform with a motion manager; 0xc0 has none and CMCapture's motion attachments dropped every frame). Both are the
defaults now: lv_isp=0 leaves the service out, lv_isp_platform=0xc0 (or 0: no property) as before. The userland side
(LVMetal's device for mediaserverd, no softpipe GL there) is default in the same change.

usage: python mk_camdefault.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:80])
    s = s.replace(old, new)


rep('''static uint32_t s_isp_platform = 0xc0;  /* lavender (mk_isp5.py): H10ISP platform without a motion manager */''',
    '''static uint32_t s_isp_platform = 0xa0;  /* lavender (mk_camdefault.py): H10ISP platform with a motion manager */''')
rep('''	uint32_t on = 0;
	PE_parse_boot_argn("lv_isp", &on, sizeof(on));''', '''	uint32_t on = 1;                        /* lavender (mk_camdefault.py): on by default */
	PE_parse_boot_argn("lv_isp", &on, sizeof(on));''')
open(path, 'w', newline='').write(s)
