"""lavender: a packed camera surface tells which 8-bit picture stands for it (patch 1592).

The preview of Video, Slo-mo and Time-lapse comes as packed 10-bit surfaces; the display shows the scaler's 8-bit
picture each of them names. CoreAnimation also hands such a surface to OpenGL ES as a picture (for the blurred
snapshot it lays over the preview while the mode or the camera changes), and the GL stand-in in backboardd can
read only the 8-bit one. It asks: setting the value "lv-twin-ask" on the packed surface makes the kernel put the
id of the picture it names now into the value "lv-twin" (0: none). Nothing is done per frame. The 8-bit pictures
get a cached mapping in the client (they had a write-combined one, which nobody used).

usage: python mk_twinvalue.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
s = open(path, newline='').read()
old = '''			if (key->isEqualTo("lv-show")) {                /* lavender: mk_scanout.py */
'''
new = '''			if (key->isEqualTo("lv-twin-ask")) {            /* lavender: mk_twinvalue.py */
				OSNumber *twin = OSNumber::withNumber(s->showID, 32);
				if (twin != NULL) {
					s->values->setObject("lv-twin", twin);
					twin->release();
				}
			}
			if (key->isEqualTo("lv-show")) {                /* lavender: mk_scanout.py */
'''
assert s.count(old) == 1, s.count(old)
open(path, 'w', newline='\n').write(s.replace(old, new))

# the 8-bit pictures are read by backboardd then: a cached mapping for it (write-combined, a picture took 60-110 ms
# to read; the scaler writes them through the pool's cached view and flushes, so a cached reader sees what the panel does)
path = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(path, newline='').read()
old = '''		t->gpuPool = true;
		t->scanoutPhys = pa;
		t->poolSize = size;
		s_ring[i] = t;
'''
new = '''		t->gpuPool = true;
		t->scanoutPhys = pa;
		t->poolSize = size;
		t->mapCache = kIOMapCopybackCache;      /* (mk_twinvalue.py) user mappings: backboardd reads the picture */
		s_ring[i] = t;
'''
assert s.count(old) == 1, s.count(old)
open(path, 'w', newline='\n').write(s.replace(old, new))
print('ok')
