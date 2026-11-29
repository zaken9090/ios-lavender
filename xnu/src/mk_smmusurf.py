"""lavender: boot-arg lv_smmu_surf - which IOSurfaces the GPU gets as they are behind the SMMU (patch 1196).

Tour sxt1 (xnu 1195, gpu_identity=0): the app switcher's cards were black (user saw it too), everything
else right. Behind the SMMU every kernel-memory BGRA surface goes to the GPU as it is; in pass-through
only contiguous ones did. lv_smmu_surf bits: 1 kernel-memory surfaces, 2 surfaces around a program's memory (wrapped); a surface
not given goes as in pass-through when not contiguous (eagl fills a texture and reads frames back).
0 = only the pool's screens. Default 3 (as now) until the test says which way.

usage: python mk_smmusurf.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rg = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(rg, '''	if (!redwood_gpu_identity() && !s->wrapped) {
		IOBufferMemoryDescriptor * bmd = OSDynamicCast(IOBufferMemoryDescriptor, s->memory);''', '''	static uint32_t smmu_surf = 99;
	if (smmu_surf == 99) {
		smmu_surf = 3;
		(void)PE_parse_boot_argn("lv_smmu_surf", &smmu_surf, sizeof(smmu_surf));     /* lavender (mk_smmusurf.py) */
	}
	/* bit 0: kernel-memory surfaces, bit 1: surfaces around a program's memory (wrapped) */
	if (!redwood_gpu_identity() && !s->gpuPool && !(smmu_surf & (s->wrapped ? 2 : 1))) {
		s->release();
		return kIOReturnUnsupported;
	}
	if (!redwood_gpu_identity() && !s->wrapped) {
		IOBufferMemoryDescriptor * bmd = OSDynamicCast(IOBufferMemoryDescriptor, s->memory);''')
print('ok')
