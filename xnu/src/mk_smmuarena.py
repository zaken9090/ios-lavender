"""lavender: behind the SMMU the GPU also gets IOSurfaces from the contiguous arena as they are (patch 1220;
boot-arg lv_smmu_arena=0: as before).

surfaceBuffer() gave the GPU a kernel-memory surface behind the SMMU only when its memory was an
IOBufferMemoryDescriptor with 64 rows past the picture (the GPU writes whole tiles). Surfaces from the
contiguous arena (mk_arena.py: BGRA, rows 64-byte aligned, 64 KB and more - full-screen app windows and
snapshots among them) are an IOSubMemoryDescriptor of the arena: refused, so eagl copied each into a
texture by CPU at every attach (glsharewhy: 1125x2436 bpr 4608 "library"; 30 MB uploads in 120-300 ms
frames when an app opens). The arena part already has the 64 rows (gpu=1 takes allocSize + 64 rows).

usage: python mk_smmuarena.py XNU_TREE   (after mk_idleflush.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


rg = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(rg, '''		uint64_t want = round_page_64(s->allocSize + 64ull * s->bytesPerRow);
		if (bmd != NULL && bmd->getLength() >= want) {''', '''		uint64_t want = round_page_64(s->allocSize + 64ull * s->bytesPerRow);
		static uint32_t smmu_arena = 99;
		if (smmu_arena == 99) {
			smmu_arena = 1;
			(void)PE_parse_boot_argn("lv_smmu_arena", &smmu_arena, sizeof(smmu_arena));  /* lavender (mk_smmuarena.py) */
		}
		if ((bmd != NULL && bmd->getLength() >= want) ||
		    (smmu_arena && s->arenaChunk >= 0 && (uint64_t)s->arenaUnits * (16u << 10) >= want)) {''')
print('ok')
