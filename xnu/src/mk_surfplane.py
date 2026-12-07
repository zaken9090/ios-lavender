"""lavender: IOSurface plane bytes-per-row where IOSurface.framework reads it (patch 1305).

Every video killed mediaserverd with SIGBUS once 1303 had fixed the alignment exception: H264SW
copied the decoded picture into the output pixel buffer ('420v', two planes) with row stride 0, so
"next row = stride*2 - width" became +0xfffff880 (a 32-bit negative added as unsigned) and the
second row went 4 GB on, into the shared cache (xnu 1304 registers, run mv3: the destination
strides on the decoder's stack were 0).

The stride came from IOSurfaceGetBytesPerRowOfPlane. In iOS 16.7 IOSurface.framework the lock
result's plane records (0x80 bytes from +0x68) are read as: +0x00 width, +0x04 height, +0x0c
offset, +0x10 bytes per row, +0x14 size, +0x18 bytes per element, +0x1a/+0x1b element width and
height (IOSurfaceClientGet...OfPlane). SweetSurface wrote the bytes per row at +0x08, which no
getter reads, so every multi-plane surface answered 0. One-plane surfaces were not affected (their
stride is at +0x28).

usage: python mk_surfplane.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


F = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'

patch(F, '''		put32(p, 0x08, pl->bytesPerRow);
		put32(p, 0x0c, pl->offset);''', '''		put32(p, 0x0c, pl->offset);
		put32(p, 0x10, pl->bytesPerRow);        /* lavender (mk_surfplane.py): where IOSurface reads it */''')
print('ok')
