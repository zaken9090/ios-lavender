"""lavender: the GPU takes mediaserverd's two-plane surfaces as they are, also those outside the GPU pool.

iOS's noise reduction keeps the levels of its pyramids in '420f' surfaces and looks at one plane as R8, as RG8 and as R16Uint. The
pool has only frames of 1000 x 1000 and more, and no room while a video is recorded. For the rest LVMetal made a copy for each
view: what was written through one was not there for the other, and a photo taken while recording got vertical stripes.

Such a surface goes through the SMMU like a window's (mk_smmusurf.py); LVMetal knows the planes' places (lvmtl_texture_iosurface_plane).

boot-arg: lv_surf_planes=0: refused, as before.

usage: python mk_surfplanes.py XNU_TREE (after mk_vfe10.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/RedwoodGPU.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''	if (!s->gpuPool && (!bpe_ok || s->planeCount > 1 || (s->bytesPerRow & 63) != 0)) {
''', '''	/* lavender (mk_surfplanes.py) */
	static uint32_t surf_planes = 99;
	if (surf_planes == 99) {
		surf_planes = 1;
		(void)PE_parse_boot_argn("lv_surf_planes", &surf_planes, sizeof(surf_planes));
	}
	bool two_ok = false;
	if (surf_planes != 0 && !s->gpuPool && s->planeCount == 2 && (s->pixelFormat == 0x34323066u || s->pixelFormat == 0x34323076u) &&
	    (s->planes[0].bytesPerRow & 63) == 0 && (s->planes[1].bytesPerRow & 63) == 0) {
		char who[32];
		proc_selfname(who, sizeof(who));
		two_ok = strcmp(who, "mediaserverd") == 0;
	}
	if (!s->gpuPool && !two_ok && (!bpe_ok || s->planeCount > 1 || (s->bytesPerRow & 63) != 0)) {
''')
open(p, 'w', newline='\n').write(s)
