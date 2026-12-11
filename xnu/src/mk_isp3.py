"""lavender: the ISP channel has a camera module and a known sensor (patch 1385).

H10ISPCaptureDeviceCreate skips a channel unless ISP_GetModuleParams (selector 14, 1688-byte struct out)
says the module is there (byte +4) and the channel's sensor ID (channel info +0x20, cached by
CacheDeviceConfigs) is one H10ISP knows (0x149, 0x229-0x248, 0x590, ...). lv_isp_sensor=ID (default 0x149).

usage: python mk_isp3.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static uint32_t s_isp_ch = 1;''', '''static uint32_t s_isp_ch = 1;
static uint32_t s_isp_sensor = 0x149;   /* lavender (mk_isp3.py): a sensor ID H10ISP knows */''')
sub('''			isp_put32(buf, len, 0x3c, a0 == 0 ? 1 : 0);''', '''			isp_put32(buf, len, 0x20, s_isp_sensor);
			isp_put32(buf, len, 0x3c, a0 == 0 ? 1 : 0);''')
sub('''	if (selector == 39 && args->scalarOutputCount >= 1) {''', '''	if (selector == 14 && args->scalarInputCount >= 1 && args->scalarInput[0] < s_isp_ch &&
	    args->structureOutput != NULL && args->structureOutputSize > 4) {
		((uint8_t *)args->structureOutput)[4] = 1;      /* ISP_GetModuleParams: the module is there */
	}
	if (selector == 39 && args->scalarOutputCount >= 1) {''')
sub('''	PE_parse_boot_argn("lv_isp_ch", &s_isp_ch, sizeof(s_isp_ch));''', '''	PE_parse_boot_argn("lv_isp_ch", &s_isp_ch, sizeof(s_isp_ch));
	PE_parse_boot_argn("lv_isp_sensor", &s_isp_sensor, sizeof(s_isp_sensor));''')
open(path, 'w', newline='\n').write(s)
print('mk_isp3: ok')
