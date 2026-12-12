r"""lavender: why an IOSurface is refused (patch 1408, DIAG).

Espresso (the camera's neural networks) asked mediaserverd's IOSurface for an operations buffer and got
kIOReturnBadArgument ("IOSurface creation failed: e00002c2", "Could not allocate operations buffer"); the
properties in the log line are cut short. The size / layout checks of SweetSurface now say which values they
refused (the first 50 refusals).

usage: python mk_surfwhy.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	if (s->width > SWEET_SURFACE_MAX_DIM || s->height > SWEET_SURFACE_MAX_DIM ||
	    s->bytesPerElement > 64 || s->elementWidth == 0 || s->elementHeight == 0) {
		return kIOReturnBadArgument;
	}
	s->bytesPerRow = sweet_dict_u32(props, "IOSurfaceBytesPerRow",
	    sweet_row_bytes(s->width, s->elementWidth, s->bytesPerElement));
	if (s->bytesPerRow < (uint64_t)sweet_div_up(s->width, s->elementWidth) * s->bytesPerElement) {
		return kIOReturnBadArgument;
	}''', '''	static int s_why;       /* lavender (mk_surfwhy.py, DIAG) */
	if (s->width > SWEET_SURFACE_MAX_DIM || s->height > SWEET_SURFACE_MAX_DIM ||
	    s->bytesPerElement > 64 || s->elementWidth == 0 || s->elementHeight == 0) {
		if (s_why++ < 50) {
			IOLog("SWEET SURF: refused %ux%u bpe %u element %ux%u format %08x\\n", s->width, s->height,
			    (unsigned)s->bytesPerElement, (unsigned)s->elementWidth, (unsigned)s->elementHeight, s->pixelFormat);
		}
		return kIOReturnBadArgument;
	}
	s->bytesPerRow = sweet_dict_u32(props, "IOSurfaceBytesPerRow",
	    sweet_row_bytes(s->width, s->elementWidth, s->bytesPerElement));
	if (s->bytesPerRow < (uint64_t)sweet_div_up(s->width, s->elementWidth) * s->bytesPerElement) {
		if (s_why++ < 50) {
			IOLog("SWEET SURF: refused %ux%u bpe %u element %ux%u: row %u bytes too short\\n", s->width, s->height,
			    (unsigned)s->bytesPerElement, (unsigned)s->elementWidth, (unsigned)s->elementHeight, (unsigned)s->bytesPerRow);
		}
		return kIOReturnBadArgument;
	}''')
open(path, 'w', newline='\n').write(s)
print('mk_surfwhy: ok')
