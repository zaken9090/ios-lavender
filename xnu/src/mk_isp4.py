"""lavender: ISP driver logging flags for H10ISP (patch 1386).

H10ISP asks the driver for its logging flags (selector 36, one scalar out); bit 4 turns on
H10ISP's verbose stderr logging. lv_isp_drvlog=FLAGS (default 0).
The torch commands (0x603 enable, 0x605/0x607 manual level, 0x612 LED levels, 0x602 disable) go to the
PM660L flash code of xnu 1376 (lv_torch_cmd); lv_isp_torch_ma=MA (default 60).

usage: python mk_isp4.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static uint32_t s_isp_sensor = 0x149;''', '''static uint32_t s_isp_drvlog = 0;       /* lavender (mk_isp4.py): driver logging flags, bit 4 = H10ISP verbose */
static uint32_t s_isp_sensor = 0x149;''')
sub('''	if (selector == 39 && args->scalarOutputCount >= 1) {''', '''	if (selector == 36 && args->scalarOutputCount >= 1) {
		args->scalarOutput[0] = s_isp_drvlog;
	}
	if (selector == 39 && args->scalarOutputCount >= 1) {''')
sub('''	PE_parse_boot_argn("lv_isp_sensor", &s_isp_sensor, sizeof(s_isp_sensor));''', '''	PE_parse_boot_argn("lv_isp_sensor", &s_isp_sensor, sizeof(s_isp_sensor));
	PE_parse_boot_argn("lv_isp_drvlog", &s_isp_drvlog, sizeof(s_isp_drvlog));''')
open(path, 'w', newline='\n').write(s)
print('mk_isp4: ok')
