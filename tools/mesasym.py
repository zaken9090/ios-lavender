#!/usr/bin/env python3
"""Name the profiler's libOSMesa samples (SPF ... in libOSMesa.8.dylib +0xOFF n N lines, xnu 1149) by function.

SYMS is `llvm-nm -n --defined-only libOSMesa.8.dylib` of the mesa-symbols artifact of the same userland
run (addresses are image offsets: the dylib's __TEXT starts at 0). Prints the busiest functions, and
the share of all libOSMesa samples the listed offsets cover (the report lists only offsets with n >= 3).

usage: mesasym.py LOG SYMS [TOP]
"""
import bisect
import collections
import re
import sys

log = open(sys.argv[1], 'rb').read().decode('utf-8', 'replace')
top = int(sys.argv[3]) if len(sys.argv) > 3 else 40
addrs, names = [], []
for line in open(sys.argv[2], encoding='utf-8', errors='replace'):
    p = line.split()
    if len(p) >= 3 and p[1] in 'tT':
        addrs.append(int(p[0], 16))
        names.append(p[2].lstrip('_'))
total = 0
m = re.search(r'SPF \S+ img libOSMesa\.8\.dylib n (\d+)', log)
if m:
    total = int(m.group(1))
by = collections.Counter()
listed = 0
pieces = re.findall(r'SPR \S+ libOSMesa\.8\.dylib \+0x([0-9a-f]+) n (\d+)', log)   # sweetprof_full=1 (xnu 1180)
if not pieces:
    pieces = re.findall(r'SPF \S+ in libOSMesa\.8\.dylib \+0x([0-9a-f]+) n (\d+)', log)
for off, n in pieces:
    i = bisect.bisect_right(addrs, int(off, 16)) - 1
    by[names[i] if i >= 0 else '?'] += int(n)
    listed += int(n)
print(f'libOSMesa samples {total}, listed by offset {listed}')
for name, n in by.most_common(top):
    print(f'{n:6d}  {100.0 * n / max(total, 1):5.1f} %  {name}')
