"""An existing lavender ADT with /product/camera "flash" = 1, as on the iPhone X.

iOS shows the flashlight (Control Centre's button, the lock screen's quick action) only when +[AVFlashlight
hasFlashlight] is true; that is MGGetBoolAnswer("camera-flash"), which the iPhone X's device tree answers with
/product/camera flash = 1. Our ADT copies /product's own properties but not its camera node, so the button was
not there. The light itself goes through mediaserverd and
the ISP driver (H10ISPDevice EnableTorch), which the kernel has to answer.
NOT for normal boots yet (2026-12-11, runs fl1211d/e/h): with "camera-flash" true (after lv_mgreset=1, MobileGestalt
caches the answer) SpringBoard's main thread waits forever in FigXPCRemoteClientCreate (the flashlight client) on
mediaserverd, whose capture server never answers without a camera device - the lock screen never comes (logo).
lv_mgreset=2 puts the cache from before back.

"panorama" = 1 is the same kind of answer (MobileGestalt "PanoramaCameraCapability"): without it the panorama processor's
creation returns -1 in the Camera app, which then waits for its picture queue until a timeout (the blur of 3-6 s at Pano's
start) and has nothing to take a panorama with. After a change here one boot needs lv_mgreset=1.

usage: python adtflash.py IN.adt OUT.adt [--back]   (--back: /product/camera removed again)
"""
import struct
import sys

import adt

src, dst = sys.argv[1], sys.argv[2]
back = "--back" in sys.argv
root, _ = adt.parse(open(src, "rb").read())
product = root.child("product")
if product is None:
    sys.exit("no /product in " + src)
product.children = [c for c in product.children if c.name != "camera"]
if not back:
    product.children.append(adt.Node("camera", [(k, struct.pack("<I", 1)) for k in ("flash", "panorama")]))
blob = adt.serialize(root)
open(dst, "wb").write(blob)
print(f"{dst}: {len(blob)} bytes, /product/camera {'removed' if back else 'flash = 1, panorama = 1'}")
