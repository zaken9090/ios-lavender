"""lavender: the torch for H10ISP command 0x603 (patch 1473).

In the Camera's Video and Slo-mo modes the flash button's "on" sends op 0x603 with 255 at +12 (the torch on, level
0..255), then 0x607 with level 0 ("keep"), and 0x602 for off; nothing lit, the kernel logged 0x603 as unknown (run
sm1216b; on 2026-12-12 the level slider path sent 0x612 levels instead, run sl1212l). Now 0x603 sets the torch to
that level (255 = 100 %, scaled by lv_isp_torch_ma like 0x612).

usage: python mk_isptorch603.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	case 0x605:
	case 0x607:             /* SetTorchManualLevel: level at +12 (0 = keep what 0x612 set) */''',
    '''	case 0x603:             /* lavender (mk_isptorch603.py): the torch on, level 0..255 at +12 */
		isp_torch(a1 > 255 ? 100 : a1 * 100 / 255);
		what = a1 != 0 ? "torch on (level)" : "torch on, level 0";
		break;
	case 0x605:
	case 0x607:             /* SetTorchManualLevel: level at +12 (0 = keep what 0x612 set) */''')
open(p, 'w', newline='\n').write(s)
print('mk_isptorch603: ok')
