"""lavender DIAG: who makes and who CPU-locks the big two-plane surfaces (the video poster in Photos).

usage: python mk_surfdiag.py XNU_TREE
"""
import sys

t = sys.argv[1]
p = f'{t}/iokit/Kernel/arm/SweetSurface.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	if (ret != kIOReturnSuccess || sweet_surface_creates_logged < 64) {''',
    '''	static uint32_t lv_sd_creates;          /* lavender DIAG (mk_surfdiag.py) */
	if (ret == kIOReturnSuccess && s->planeCount == 2 && s->width >= 1000 && s->height >= 1000 && lv_sd_creates < 80) {
		lv_sd_creates++;
		IOLog("SWEET SURF DIAG: %s create id %u %ux%u fmt 0x%x planes bpr %u/%u off %u/%u h %u/%u\\n", s->creator, s->id,
		    s->width, s->height, s->pixelFormat, s->planes[0].bytesPerRow, s->planes[1].bytesPerRow, s->planes[0].offset,
		    s->planes[1].offset, s->planes[0].height, s->planes[1].height);
	}
	if (ret != kIOReturnSuccess || sweet_surface_creates_logged < 64) {''')
sub('''	lv_surface_fresh(s, ((uintptr_t)options & kIOSurfaceLockReadOnly) != 0);       /* lavender: mk_gpuwinval.py */''',
    '''	lv_surface_fresh(s, ((uintptr_t)options & kIOSurfaceLockReadOnly) != 0);       /* lavender: mk_gpuwinval.py */
	{
		static uint32_t lv_sd_locks;            /* lavender DIAG (mk_surfdiag.py) */
		if (s->planeCount == 2 && s->width >= 1000 && s->height >= 1000 && lv_sd_locks < 120) {
			char nm[32];
			proc_selfname(nm, sizeof(nm));
			lv_sd_locks++;
			IOLog("SWEET SURF DIAG: %s locks id %u %ux%u (%s)\\n", nm, s->id, s->width, s->height,
			    ((uintptr_t)options & kIOSurfaceLockReadOnly) ? "read" : "write");
		}
	}''')
open(p, 'w', newline='\n').write(s)
print('mk_surfdiag: ok')
