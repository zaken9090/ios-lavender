"""lavender: METAL-PLAN stage 0 - the accelerator service names a Metal driver when asked (patch 1226).

Metal (MTLRegisterDevices / IOGPU registerDevices) finds the IOAcceleratorES service SweetFramebuffer publishes,
reads MetalPluginName and MetalPluginClassName and, without them, passes it over ("Zero Metal services found").
Boot-arg lv_metal_plugin=NAME puts MetalPluginName = NAME (bundle /System/Library/Extensions/NAME.bundle) and
MetalPluginClassName = lv_metal_class (default LVMetalDevice) on it. Without the boot-arg nothing changes.

usage: python mk_metalkeys.py XNU_TREE   (after mk_unlockclean.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(p, newline='').read()
NL = '\\n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		accel->setName("sgx");
		if (accel->attach(this)) {''', '''		accel->setName("sgx");
		{
			/* lavender (mk_metalkeys.py, METAL-PLAN stage 0): a Metal driver named only on request */
			char plugin[64] = "", cls[64] = "LVMetalDevice";
			if (PE_parse_boot_argn("lv_metal_plugin", plugin, sizeof(plugin)) && plugin[0] != 0) {
				(void)PE_parse_boot_argn("lv_metal_class", cls, sizeof(cls));
				accel->setProperty("MetalPluginName", plugin);
				accel->setProperty("MetalPluginClassName", cls);
				IOLog("SWEET FB: IOAcceleratorES names Metal plugin %s, class %s''' + NL + '''", plugin, cls);
			}
		}
		if (accel->attach(this)) {''')
open(p, 'w', newline='\n').write(s)
print('ok')
