"""lavender: no step in the hardware path's darkest tones.

The curve is a square root with a linear foot up to 1/64 of full scale. The NEON path's foot meets the root there; the
hardware's had half that slope, and the output jumped from 16 to 32 of 255 at the joint. A grey shadow whose green was just
above the joint and whose red and blue were just below it came out as 3, 33, 6: green edges around everything dark.

usage: python mk_vfgamma.py XNU_TREE (after mk_ltm.py)
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
old = '''			if (x < 256) {
				y = x * 4;
'''
assert s.count(old) == 1
s = s.replace(old, '''			if (x < 256) {
				y = x * 8;              /* (mk_vfgamma.py) the root's value at 256: 2048 */
''')
open(p, 'w', newline='\n').write(s)
print("ok")
