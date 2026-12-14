r"""lavender: the back camera reports its autofocus to H10ISP (patch 1450).

H10ISP marks a stream as one with a focus actuator from bit 0 of the channel info word at +0x30 (ISP command
0x10d); without it the stream's supported properties leave out the focus commands (ManualFocusNow, LockAFNow and
the others that need that bit). iOS's autofocus processor (CMCapture) reads the supported properties when it is
created, so it never sent a manual focus or a focus lock: the Camera app's time-lapse waits for a focus lock
before its first frame and recorded nothing (the ISP never got 0x702 / 0x840f). Now channel 0 (the back camera,
with its voice-coil actuator) sets the bit; the front camera (fixed focus) does not. Boot-arg lv_cam_afcap=0
leaves the bit out as before.

usage: python mk_afcap.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''			isp_put16(buf, len, 0x1a, a0 == 0 ? 0x0101 : 0);
		}''', '''			isp_put16(buf, len, 0x1a, a0 == 0 ? 0x0101 : 0);
			/* lavender (mk_afcap.py): bit 0 at +0x30 = a focus actuator: the stream supports the focus
			 * commands (ManualFocusNow, LockAFNow, ...), which iOS's autofocus processor checks */
			uint32_t afcap = 1;
			(void)PE_parse_boot_argn("lv_cam_afcap", &afcap, sizeof(afcap));
			isp_put32(buf, len, 0x30, a0 == 0 && afcap ? 1 : 0);
		}''')
open(path, 'w', newline='').write(s)
print('ok')
