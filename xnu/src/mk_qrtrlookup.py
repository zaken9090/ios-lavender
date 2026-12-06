"""lavender: log which services the ADSP looks up on our QRTR node (patch 1271, diagnostic).

The ADSP announces its own services (TopazAudio "ADSP service ..."), but the sensor manager (QMI 0x100) never
appears. On Android the ADSP sensors look up services the apps side serves (the sensor registry 0x10F from the
sensors daemon, among others). Each NEW_LOOKUP now logs the service, version and instance it asks for
("qrtr: ADSP looks up service N"), so we can tell what the sensors wait for. Every lookup is still answered with
the end-of-list marker (and the pd-mapper for 0 / 0x40), as before.

usage: python mk_qrtrlookup.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazAudio.cpp'
s = open(path, newline='').read()
old = '''	case QRTR_TYPE_NEW_LOOKUP:
		q_lookups++;
'''
new = '''	case QRTR_TYPE_NEW_LOOKUP:
		q_lookups++;
		LOG("t=%u.%03u qrtr: ADSP looks up service %x v%u inst %x (from %u:%x)", T, c.a, c.b & 0xFF, c.b >> 8,
		    src_node, src_port);    /* lavender: mk_qrtrlookup.py */
'''
assert s.count(old) == 1
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('ok')
