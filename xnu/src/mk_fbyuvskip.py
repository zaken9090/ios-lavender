"""lavender: a two-plane 4:2:0 display layer is not drawn a second time as a 32-bit one (patch 1470).

Photos' video view (also the one in Camera) showed, over the video, a band of four squeezed copies of the picture
with a yellow tint and a block of teal stripes. backboardd hands the paused or playing video to the display as its own
layer: a 1080x1920 '420f' surface it rotates with M2S, made with 4 bytes an element and 4352 bytes a row (room for
BGRA; its planes are 1088 bytes a row). SweetFramebuffer's fit path drew it right as a 4:2:0 layer under the UI, and
then its 32-bit pass, which checks bytes per element only, drew the same surface again over everything: the luma
plane read as BGRA (four rows of it in one row of pixels, so four squeezed copies) and the chroma plane after it (the
teal stripes), 1080 logical pixels wide, blended by the luma bytes taken as alpha. The surface's memory was clean
(DIAG lv:surfdump), the layer list showed the same surface on layer 2 only (DIAG 1469, run al1216a).

usage: python mk_fbyuvskip.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		if (s == NULL || s == fSurface) {
			OSSafeReleaseNULL(s);
			continue;
		}
		(void)topaz_surface_drawn(s, 100);
		uintptr_t src = s->kernelAddress();''', '''		if (s == NULL || s == fSurface) {
			OSSafeReleaseNULL(s);
			continue;
		}
		/* lavender (mk_fbyuvskip.py): a 4:2:0 layer was drawn above already (its bytes per element can say 4) */
		if (sweet_fb_fit_on() && s->planeCount == 2 &&
		    (s->pixelFormat == 0x34323066u || s->pixelFormat == 0x34323076u)) {
			s->release();
			continue;
		}
		(void)topaz_surface_drawn(s, 100);
		uintptr_t src = s->kernelAddress();''')
open(path, 'w', newline='\n').write(s)
print('mk_fbyuvskip: ok')
