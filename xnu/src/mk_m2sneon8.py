"""lavender: the P3 colours and the 10-bit packing in 8 and 16 bits (patch 1490).

mk_m2sneon.py's loops widened luma to 16 bits and chroma to 32. The luma change is at most 6: one saturating addition of
bytes; the two chroma rows of the matrix fit 16 bits when the larger term is taken out (LavenderM2Neon.h says why that is
exact); the packing is two table lookups and two shifts for twelve samples. The same bytes: tests/m2sneon.c goes through
every chroma pair.

usage: python mk_m2sneon8.py XNU_TREE
"""
import os
import sys

H = os.path.dirname(os.path.abspath(__file__))
with open(sys.argv[1] + '/iokit/Kernel/arm/LavenderM2Neon.h', 'w', newline='\n') as f:
    f.write(open(H + '/LavenderM2Neon.h', newline='').read())
print('mk_m2sneon8: ok')
