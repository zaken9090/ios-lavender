r"""lavender: eagl knows a display-sized target by width >= 800 and height >= 1700 (was 1000 / 2000), so that the
iPhone XR canvas (828x1792 @2x, tools/adtxr.py) counts as the display as the iPhone X's 1125x2436 does: memo,
scanout surfaces, deferred flushes, damage, frame lines. No other surface of these sizes is drawn into on the
iPhone X canvas (CA's full-screen offscreen targets are the canvas' size).

usage: python patch_xr.py EAGL_C   (the last of the eagl patches)
"""
import re
import sys

path = sys.argv[1]
s = open(path, newline='').read()
s, a = re.subn(r'width >= 1000 && (\S*?height) >= 2000', r'width >= 800 && \1 >= 1700', s)
s, b = re.subn(r'width < 1000 \|\| (\S*?height) < 2000', r'width < 800 || \1 < 1700', s)
assert a >= 5 and b >= 3, (a, b)
open(path, 'w', newline='\n').write(s)
print('ok', a, b)
