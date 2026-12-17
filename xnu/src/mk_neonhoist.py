"""lavender: the NEON JPEG and ISP loops with their tables and counts in registers (patch 1507).
Profile ht1218h (Photo preview, kernel threads): the JPEG block coder reloaded the Huffman table pointers for every
coefficient and the ISP's horizontal scaling reloaded the row width for every eight samples (a store through a byte
pointer could have changed them, as far as the compiler knew), and the colour noise filter's eight neighbours stayed a
loop with a branch. Same output byte for byte (tests/jpegneon.cpp, tests/ispneon.cpp); on the phone's in-order Silver
cores the loads cost more than on the test machine. This copies the two headers in again.
usage: python mk_neonhoist.py XNU_TREE
"""
import os
import shutil
import sys
T = sys.argv[1]
H = os.path.dirname(os.path.abspath(__file__))
for h in ('LavenderJpegNeon.h', 'LavenderIspNeon.h'):
    shutil.copy(os.path.join(H, h), T + '/iokit/Kernel/arm/' + h)
print('mk_neonhoist: ok')
