"""lavender: CX stays at its level while the camera runs, also with the display off.

With the display off the kernel takes its votes for CX back (860 -> 784 mV) and the GPU's source off. The camera's blocks are
on the same rail, with their clocks at 300 MHz and above: the screen that locked itself over a running camera hung the phone
for good, buses included, so that no watchdog got through. The votes now wait until the camera's power is off.

usage: python mk_camcx.py XNU_TREE (after mk_cammod.py)
"""
import sys

root = sys.argv[1]


def edit(path, old, new):
    p = root + '/' + path
    s = open(p, newline='').read()
    assert s.count(old) == 1, (path, old[:80])
    open(p, 'w', newline='\n').write(s.replace(old, new))


edit('iokit/Kernel/arm/TopazRpm.cpp',
     'lv_gpu_boot_lvl >= 0x180 && lv_gpu_scr_off != 0;\n		if (scr_off && !lv_gpu_rail_low) {',
     'lv_gpu_boot_lvl >= 0x180 && lv_gpu_scr_off != 0 &&\n		    !lv_cam_powered();              /* (mk_camcx.py) its blocks are on this rail */\n		if (scr_off && !lv_gpu_rail_low) {')
edit('iokit/Kernel/arm/TopazRpm.cpp', "/* CX's set point: PM660L S3",
     "extern \"C\" bool lv_cam_powered(void);             /* bsd/dev/sweet_cam.c (mk_camcx.py) */\n\n/* CX's set point: PM660L S3")
edit('bsd/dev/sweet_cam.c', '''uint32_t lv_cam_vfe_enabled(void);
uint32_t
''', '''bool lv_cam_powered(void);              /* lavender (mk_camcx.py) */
bool
lv_cam_powered(void)
{
	return cam_busy != 0;                   /* from the power-up to the power-down, the standby included */
}

uint32_t lv_cam_vfe_enabled(void);
uint32_t
''')
print("ok")
