"""lavender: the ISP's platform is one without a motion manager (patch 1388).

H10ISP picks its platform table entry from the AppleH10CamIn property "sensor-type" (first byte; not found:
entry 0). Entry 0 (and the iPhone X ones) start an H10ISPMotionManager whose initialisation thread asks
CoreMotion, which asks locationd over a synchronous XPC; locationd here never answers (it waits for
FairPlay), so closing the capture device waits for that thread forever and with it every later camera
client, the flashlight included. Platform 0xc0 has the same rear + front modules and no motion manager.
lv_isp_platform=ID (default 0xc0; 0 = no property, as before).

usage: python mk_isp5.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''class AppleH10CamIn : public IOService {''', '''static uint32_t s_isp_platform = 0xc0;  /* lavender (mk_isp5.py): H10ISP platform without a motion manager */

class AppleH10CamIn : public IOService {''')
sub('''	setProperty(kIOUserClientClassKey, "AppleH10CamInUserClient");
	registerService();''', '''	setProperty(kIOUserClientClassKey, "AppleH10CamInUserClient");
	PE_parse_boot_argn("lv_isp_platform", &s_isp_platform, sizeof(s_isp_platform));
	if (s_isp_platform != 0) {
		uint8_t pt = (uint8_t)s_isp_platform;
		OSData *d = OSData::withBytes(&pt, 1);
		if (d != NULL) {
			setProperty("sensor-type", d);
			d->release();
		}
	}
	registerService();''')
open(path, 'w', newline='\n').write(s)
print('mk_isp5: ok')
