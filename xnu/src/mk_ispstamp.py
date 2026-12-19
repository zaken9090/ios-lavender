"""lavender: a camera frame carries the time of its tick, not the time its picture was ready.

The moment of readiness shakes by a few milliseconds, and CMCapture leaves preview frames out when their times are uneven:
Slo-mo showed 35..50 of its 60 frames a second (timeline of 164 frames: the 39 that came less than 15.8 ms after the one
before were lost). The ISP's tick is even and always in the past: 60 of 60, also while recording. An even time that was led to
the moment of readiness made it worse, as half of the frames then came from the future. lv_isp_stamp=1: as before.

usage: python mk_ispstamp.py XNU_TREE (after mk_m2slazy.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()
old = 'static uint32_t s_isp_stamp = 1;        /* lavender (mk_ispfast.py): lv_isp_stamp=0 stamps frames before the conversion */'
assert s.count(old) == 1
s = s.replace(old, 'static uint32_t s_isp_stamp = 0;        /* lavender (mk_ispfast.py, mk_ispstamp.py): 1 stamps frames when they are ready */')
open(p, 'w', newline='\n').write(s)
print("ok")
