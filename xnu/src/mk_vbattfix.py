"""lavender: the LVM battery voltage above 4000 mV (patch 1273).

LavenderMetrics read the fuel gauge's VBATT (122.07 uV a step) as a signed 16-bit number: from 32768 steps
(4000 mV) up it came out negative ("bat -3789 mV" for 4211 mV on a full battery). VBATT is unsigned; the
current stays signed (negative = charging).

usage: python mk_vbattfix.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderMetrics.cpp'
s = open(path, newline='').read()
old = 'int mv = (int)(int16_t)(b[0] | (b[1] << 8)) * 12207 / 100000;'
new = 'int mv = (int)((uint32_t)(uint16_t)(b[0] | (b[1] << 8)) * 12207 / 100000);   /* lavender: mk_vbattfix.py, unsigned */'
assert s.count(old) == 1
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('ok')
