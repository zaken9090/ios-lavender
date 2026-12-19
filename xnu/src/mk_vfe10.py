"""lavender: the pixel path gets all ten bits of the raw samples: no green rings in the shadows of the preview.

With the bus' input/output format register (0x088) at its reset value the pixel path sees 8 bits of each sample: the levels came
in steps of four raw counts and everything below the first step was black. Green passed it first, red and blue (less sensitive)
later: dark parts had green rings, then black. Bits 13:12 = 1 say 10 bits.

usage: python mk_vfe10.py XNU_TREE (after mk_aematrix.py)
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
old = '''	wr(cr_vfe, 0x564, 0x04000400);
'''
assert s.count(old) == 1
s = s.replace(old, '''	wr(cr_vfe, 0x088, (rd(cr_vfe, 0x088) & ~0x3000u) | 0x1000);     /* (mk_vfe10.py) 10-bit samples */
''' + old)
open(p, 'w', newline='\n').write(s)
