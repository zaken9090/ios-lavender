r"""lavender: the ISP channel info names the camera module (patch 1414).

H10ISP builds the ModuleInfo of a stream from the channel info (0x10d): integrator +0x14 (u16), lens +0x18 (u16),
focus +0x1a (u8), actuator +0x1b (u8). All were 0. CMCapture's motion attachments processor (Live Photo movie,
video stabilisation) looks up the focal length characterisation of the module in the camera tuning by these IDs:
a module with a focus ID and an actuator ID is matched by integrator + lens + actuator, any other by its lens ID
alone. With zeros the back camera took the second way, which wants a value the back camera's entries do not
have: the processor was never created (-12783, logged nowhere), BWMotionAttachmentsNode dropped every frame, and
no frame reached the stabiliser or the movie encoder.

The back camera is an autofocus module of the first integrator / lens / actuator the tuning knows now, the front
camera a fixed-focus module with the first lens.

usage: python mk_ispmodule.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()
old = '''			isp_put32(buf, len, 0xb4, 3);   /* (mk_ispstill.py) still metadata pool id */
'''
new = '''			isp_put32(buf, len, 0xb4, 3);   /* (mk_ispstill.py) still metadata pool id */
			/* lavender (mk_ispmodule.py): the module's IDs (H10ISP's ModuleInfo): integrator, lens, and for the
			 * back camera focus + actuator (an autofocus module); the tuning's focal length characterisation
			 * is looked up by them - without one there is no motion attachments processor */
			isp_put16(buf, len, 0x14, 1);
			isp_put16(buf, len, 0x18, 1);
			isp_put16(buf, len, 0x1a, a0 == 0 ? 0x0101 : 0);
'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('mk_ispmodule: ok')
