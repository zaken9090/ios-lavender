"""An existing lavender ADT with /product/camera "flash" = 1, as on the iPhone X.

iOS shows the flashlight (Control Centre's button, the lock screen's quick action) only when +[AVFlashlight
hasFlashlight] is true; that is MGGetBoolAnswer("camera-flash"), which the iPhone X's device tree answers with
/product/camera flash = 1. Our ADT copies /product's own properties but not its camera node, so the button was
not there. Only "flash" is set here (no other camera capability). The light itself goes through mediaserverd and
the ISP driver (H10ISPDevice EnableTorch), which the kernel has to answer.
NOT for normal boots yet (2026-12-11, runs fl1211d/e/h): with "camera-flash" true (after lv_mgreset=1, MobileGestalt
caches the answer) SpringBoard's main thread waits forever in FigXPCRemoteClientCreate (the flashlight client) on
mediaserverd, whose capture server never answers without a camera device - the lock screen never comes (logo).
lv_mgreset=2 puts the cache from before back.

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
    product.children.append(adt.Node("camera", [("flash", struct.pack("<I", 1))]))
blob = adt.serialize(root)
open(dst, "wb").write(blob)
print(f"{dst}: {len(blob)} bytes, /product/camera {'removed' if back else 'flash = 1'}")
