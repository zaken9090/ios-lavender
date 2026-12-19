"""lavender: the focus settles on a scene with less detail than the one before.

A climb that finds less than 30 % of the locked sharpness has the whole range scanned; the climb at the end of that scan was
compared with the same old sharpness, so the lens scanned again and again, the picture blurred, until the old scene was back.
A scan starts from nothing: what it finds is the best there is.

usage: python mk_afhunt.py XNU_TREE (after mk_camcx.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()

old = '			isp_af_scan("climb found little", mean);\n'
assert s.count(old) == 1
s = s.replace(old, '			s_afs.lockv = 0;                /* (mk_afhunt.py) not compared with it again */\n' + old)
open(p, 'w', newline='\n').write(s)
print("ok")
