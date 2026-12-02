"""lavender: METAL-PLAN stage 3 - IOSurfaces of 1, 2 and 8 bytes per pixel to the GPU (patch 1229).

RedwoodGPU shared only 4-byte surfaces (plus the GPU pool's) with the GPU: an early try that shared everything
contiguous (text masks LA08 with 640/480-byte rows) stopped the GPU. PosterBoard hands AegirPoster 1125x2436 'A008'
surfaces (1 byte, rows of 1152) as Metal render targets. Now also 1/2/8-byte one-plane surfaces whose rows are 64-byte
aligned go to the GPU (the GL path still imports only BGRA: osmesa_surface_resource checks the format itself).
Boot-arg lv_surf_bpe=0: 4-byte only, as before.

usage: python mk_surfbpe.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	if (!s->gpuPool && (s->bytesPerElement != 4 || s->planeCount > 1 || (s->bytesPerRow & 63) != 0)) {''',
    '''	static uint32_t surf_bpe = 99;
	if (surf_bpe == 99) {
		surf_bpe = 1;
		(void)PE_parse_boot_argn("lv_surf_bpe", &surf_bpe, sizeof(surf_bpe));      /* lavender (mk_surfbpe.py) */
	}
	bool bpe_ok = s->bytesPerElement == 4 || (surf_bpe && (s->bytesPerElement == 1 || s->bytesPerElement == 2 ||
	    s->bytesPerElement == 8));
	if (!s->gpuPool && (!bpe_ok || s->planeCount > 1 || (s->bytesPerRow & 63) != 0)) {''')
open(p, 'w', newline='\n').write(s)
print('ok')
