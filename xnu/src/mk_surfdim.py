r"""lavender: larger IOSurfaces (patch 1409).

The camera's neural networks (Espresso, in mediaserverd) lay their operations buffer out as one wide surface:
21072 x 8 'yuvs' was refused by the 16384 limit ("IOSurface creation failed: e00002c2", "Could not allocate
operations buffer"), and with that one allowed the next network asked for 163073 x 8. The width / height
limit is now 1 << 20: the allocation limit (SWEET_SURFACE_MAX_ALLOC) and the 64-bit size sums cover the rest.

usage: python mk_surfdim.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/SweetSurface.cpp'
s = open(path, newline='').read()
old = '#define SWEET_SURFACE_MAX_DIM           16384'
assert s.count(old) == 1
s = s.replace(old, '#define SWEET_SURFACE_MAX_DIM           (1u << 20)   /* lavender (mk_surfdim.py) */')
open(path, 'w', newline='\n').write(s)
print('mk_surfdim: ok')
