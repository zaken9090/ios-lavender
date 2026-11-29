"""lavender: GPU buffers behind the SMMU mapped write-combined for the program (patch 1192, gpu_identity=0).

Run sx2 (xnu 1191): with the SMMU translating, the base makes buffers ordinary cached memory
(gpu_cached=1 by default in that mode) and pushes them out of the cache before every submission:
~4 MB, 1.3 ms a submission - home 16.7 fps instead of 24. Asking IOKit for write-combined buffers
(gpu_cached=0, run sx3) stopped the phone at the first buffer (the base's note: IOBMD then makes them
contiguous, from memory the kernel cannot map back).

Now, as Linux's arm64 does for such memory: the buffer is ordinary kernel memory (pages anywhere, the
SMMU maps them), pushed out of the cache once when made (its zeroes), and the program's mapping is
write-combined (clientMemoryForType). Nothing writes it through the kernel's cached view after that,
except zeroing a kept buffer given again (gpu_keep=2), which is pushed out at once. No pushes per
submission. gpu_cached=1 keeps the old way.

usage: python mk_gpusmmuwc.py XNU_TREE   (after mk_gpusmmu1.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rg = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(rg, '''	cached = redwood_gpu_identity() ? 0 : 1;        /* pool memory is write-combined already */
''', '''	cached = 0;     /* lavender (mk_gpusmmuwc.py): behind the SMMU too - ordinary pages, the program's view write-combined */
''')
patch(rg, '''			if (gGPUKeep == 2) {
				bzero(b->kernel, (size_t) b->size);
			}''', '''			if (gGPUKeep == 2) {
				bzero(b->kernel, (size_t) b->size);
				if (!redwood_gpu_identity()) {
					redwood_gpu_to_memory(b->kernel, b->size);      /* (cached kernel view: mk_gpusmmuwc.py) */
				}
			}''')
patch(rg, '''	memory = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task, kIODirectionInOut | kIOMemoryKernelUserShared |
	    (gGPUCached ? 0 : kIOMapWriteCombineCache), (vm_size_t) size, PAGE_SIZE);''', '''	/* lavender (mk_gpusmmuwc.py): ordinary pages always (a write-combined IOBMD stopped the phone, run sx3) */
	memory = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task, kIODirectionInOut | kIOMemoryKernelUserShared,
	    (vm_size_t) size, PAGE_SIZE);''')
patch(rg, '''	if (gGPUCached) {
		redwood_gpu_to_memory(memory->getBytesNoCopy(), size);
	}
''', '''	redwood_gpu_to_memory(memory->getBytesNoCopy(), size);     /* its zeroes into memory, out of the cache */
''')
patch(rg, '''		*options = (redwood_gpu_identity() && OSDynamicCast(IOBufferMemoryDescriptor, b->memory) == NULL) ?
		    kIOMapWriteCombineCache : 0;''', '''		*options = (redwood_gpu_identity() && OSDynamicCast(IOBufferMemoryDescriptor, b->memory) == NULL) ?
		    kIOMapWriteCombineCache : 0;
		if (!redwood_gpu_identity() && !gGPUCached && b->surface == NULL) {
			*options = kIOMapWriteCombineCache;     /* lavender (mk_gpusmmuwc.py): the program writes past the cache */
		}''')
print('ok')
