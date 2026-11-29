"""lavender: GPU top clock 647 MHz by default again (patch 1198).

647 MHz was taken back to 588 (mk_gpu588.py) for hangs and coloured noise in blur. The cause was the
highest-bank-bit mismatch fixed in 1187 (Mesa's 2 vs the kernel's UCHE 1). Since then at 647: bb1-bb4
(4 boots, 0 hangs) and hz1 (kernel 1197, 5-round app tour on a warm phone, GPU at 647 MHz up to 100 % of the
time, 0 hangs, blur clean). Gain is small (home 25.8 / settings 58.8 vs 25.4 / 57.0 at 588: frames wait on
memory) but free. lv_gpu_hi=588 gives the old top; a GPU hang still drops to 588 for good (lv_gpu_safe).

usage: python mk_gpu647default.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/TopazRpm.cpp',
      '''static uint32_t lv_gpu_hi_mhz = 588;            /* lv_gpu_hi: the governor's top clock (mk_gpu588.py: 647 by hand) */''',
      '''static uint32_t lv_gpu_hi_mhz = 647;            /* lv_gpu_hi: the governor's top clock (mk_gpu647default.py, after 1187) */''')
print('ok')
