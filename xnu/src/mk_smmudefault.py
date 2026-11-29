"""lavender: the GPU behind the SMMU by default (patch 1197).

Runs sx6 / sxt1-sxt4 (xnu 1195-1196, gpu_identity=0): GPU buffers from iOS's own RAM through the SMMU,
write-combined pages, as fast as the identity-mapped pool (home ~25, settings ~59 fps), no hang in tours.
The pool then holds only backboardd's screens: peak 80-81 MB (identity: 334 MB).
Tours sxt3 / sxt4: kernel-memory IOSurfaces given to the GPU as they are made the app switcher's cards
black (GPU-written, read back through the CPU's cache); surfaces around a program's memory are fine.

Defaults now: gpu_identity 0 (1 = the old pass-through pool, which needs the 2.81 GB ADT), lv_smmu_surf 2
(kernel-memory surfaces go as in pass-through when not contiguous: a texture filled from them).
With this the ADT gives iOS the pool's RAM (tools/mkadt.py: RAM from 0xa9000000, pool 128 MB).

usage: python mk_smmudefault.py XNU_TREE   (after mk_smmusurf.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


adr = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
patch(adr, '''/* boot-arg gpu_identity (default 1): the SMMU passes addresses through (TopazGpuW G1), GPU VA = PA */
static uint32_t gpu_identity = 1;''', '''/*
 * boot-arg gpu_identity: 1 = the SMMU passes addresses through (TopazGpuW G1), GPU VA = PA, buffers from the
 * pool. lavender (mk_smmudefault.py): default 0 - the SMMU translates, buffers from iOS's RAM.
 */
static uint32_t gpu_identity = 0;''')
rg = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(rg, '''	if (smmu_surf == 99) {
		smmu_surf = 3;''', '''	if (smmu_surf == 99) {
		smmu_surf = 2;          /* (mk_smmudefault.py: kernel-memory surfaces made black switcher cards, sxt3) */''')
print('ok')
