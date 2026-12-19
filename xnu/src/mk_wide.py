"""lavender: the still's enlargement also makes pictures wider than 4096.

A time-lapse's frames are stills of 4224 x 2376. Their noise reduced picture (mk_cppstill.py) was to be enlarged by lv_neon_fit(), whose
tables ended at 4096: it refused, and iOS got the buffer as it was: the finished movie showed coloured stripes instead of the
scene. The tables hold 4608 now.

usage: python mk_wide.py XNU_TREE (after mk_camddr.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderNeon.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('	static struct scn_h8 t[2][512];\n', '	static struct scn_h8 t[2][FIT_W / 8];\n')
sub('	static uint8_t h[2][4096 + 16];\n', '	static uint8_t h[2][FIT_W + 16];\n')
sub('g[6] > 4096 ||', 'g[6] > FIT_W ||')
sub('bool lv_neon_fit(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8]);\n',
    '''bool lv_neon_fit(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8]);
#define FIT_W   4608u                   /* (mk_wide.py) a time-lapse's still is 4224 wide */
''')
open(p, 'w', newline='\n').write(s)
