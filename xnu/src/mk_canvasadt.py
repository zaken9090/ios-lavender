r"""lavender: the presented canvas is the ADT's (arm-io/disp0 canvas-width / canvas-height), as user space reads it
(IOMobileFramebuffer.framework takes them from the service's provider); 1125x2436 (iPhone X) stays the default when
they are missing (patch 1217). An iPhone XR canvas (828x1792 @2x, tools/adtxr.py) is smaller than the panel: the
centring offsets are kept at 0 and VIG0's QSEED3 scales the whole frame up to 1080x2340 (sweetfb_fit, default 1).

usage: python mk_canvasadt.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


F = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
patch(F, r'''		fLogicalW = SWEET_FB_LOGICAL_W;
		fLogicalH = SWEET_FB_LOGICAL_H;
	}
	/* x rounded down to 4 pixels: the panel window must start 16-byte aligned (MDP fetch) */
	fOffX = ((int32_t)(fLogicalW - fWidth) / 2) & ~3;
	fOffY = (int32_t)(fLogicalH - fHeight) / 2;''', r'''		fLogicalW = SWEET_FB_LOGICAL_W;
		fLogicalH = SWEET_FB_LOGICAL_H;
	}
	/* lavender (mk_canvasadt.py): the ADT's canvas, the size user space reads from disp0 */
	if (!native && provider != NULL) {
		OSData *cw = OSDynamicCast(OSData, provider->getProperty("canvas-width"));
		OSData *ch = OSDynamicCast(OSData, provider->getProperty("canvas-height"));
		if (cw != NULL && ch != NULL && cw->getLength() >= 4 && ch->getLength() >= 4) {
			uint32_t cwv = *(const uint32_t *)cw->getBytesNoCopy(), chv = *(const uint32_t *)ch->getBytesNoCopy();
			if (cwv >= 320 && chv >= 480 && cwv <= 4096 && chv <= 4096) {
				fLogicalW = cwv;
				fLogicalH = chv;
			}
		}
	}
	/* x rounded down to 4 pixels: the panel window must start 16-byte aligned (MDP fetch) */
	fOffX = ((int32_t)(fLogicalW - fWidth) / 2) & ~3;
	fOffY = (int32_t)(fLogicalH - fHeight) / 2;
	if (fOffX < 0 || fOffY < 0) {
		fOffX = fOffY = 0;              /* lavender: a canvas smaller than the panel is only shown scaled */
	}''')
print('ok')
