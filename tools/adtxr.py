"""An existing lavender ADT drawn at the iPhone XR's canvas: 828x1792 @2x instead of the iPhone X's 1125x2436 @3x.

The display driver (SweetFramebuffer) takes the canvas from arm-io/disp0 canvas-width / canvas-height and VIG0's
QSEED3 scales a full frame of it to the panel (1080x2340); UIKit picks its screen class (status bar, artwork,
point size 414x896) by /product artwork-device-subtype (1792) and artwork-scale-factor (2), as in the first
project (mkadt_lavender.py --xr). ~46 % fewer pixels for CoreAnimation and the GPU; the picture is upscaled 1.3x.

usage: python adtxr.py IN.adt OUT.adt [--back]   (--back: the iPhone X canvas again)
"""
import struct
import sys

import adt


def u32(v):
    return struct.pack("<I", v)


src, dst = sys.argv[1], sys.argv[2]
back = "--back" in sys.argv
root, _ = adt.parse(open(src, "rb").read())
disp = root.child("arm-io").child("disp0")
disp.set("canvas-width", u32(1125 if back else 828))
disp.set("canvas-height", u32(2436 if back else 1792))
product = root.child("product")
if product is not None:
    product.set("artwork-device-subtype", u32(2436 if back else 1792))
    product.set("artwork-scale-factor", u32(3 if back else 2))
else:
    print("no /product: only the canvas changed")
blob = adt.serialize(root)
open(dst, "wb").write(blob)
print(f"{dst}: {len(blob)} bytes, canvas {'1125x2436 @3x' if back else '828x1792 @2x'}")
