"""lavender: SMMU-mode GPU buffers made write-combined page by page (patch 1193, gpu_identity=0).

Run sx4 (xnu 1192): asking for a write-combined user mapping (clientMemoryForType) did nothing.
IOMemoryDescriptor::memoryReferenceMap changes the cache mode with mach_make_memory_entry(MAP_MEM_ONLY),
which refuses an IOBufferMemoryDescriptor's entry (made with MAP_MEM_USE_DATA_ADDR, not an object entry),
and the error is overwritten by the vm_map_enter_mem_object that follows. So the program wrote through
the cache, nothing pushed it out (no pushes per submission any more), the GPU read stale command
buffers and hung (no SMMU fault, CP busy in IB1), home screen black.

Now: each page of the buffer gets the write-combined attribute itself, pmap_set_cache_attributes(),
as vm_object_change_wimg_mode does: the page's attribute is what every mapping of it uses (vm_fault enters
pages with flags 0 = the page's own attribute), so the kernel's view and the program's are both
write-combined, and pmap cleans the page out of the cache on the change. The physical aperture stays
cacheable here (no PPL, so no __ARM_PTE_PHYSMAP__): a cacheable alias nobody uses, as Linux's arm64 has for
its write-combined DMA buffers. Before the buffer's memory is let go its pages get the default back.
The useless clientMemoryForType hunk of 1192 is taken out. gpu_cached=1 keeps the old way (cached,
pushed per submission).

usage: python mk_gpusmmuwc2.py XNU_TREE   (after mk_gpusmmuwc.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rg = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(rg, '''extern "C" void redwood_gpu_watchdog(void);
''', '''extern "C" void redwood_gpu_watchdog(void);

/*
 * lavender (mk_gpusmmuwc2.py): behind the SMMU, the buffers' pages themselves are write-combined
 * (osfmk/arm/memory_types.h: VM_WIMG_WCOMB 0x6, VM_WIMG_DEFAULT 0x2). Every mapping of a page uses
 * its attribute; pmap cleans the page out of the cache when it changes.
 */
extern "C" void pmap_set_cache_attributes(ppnum_t pn, unsigned int cacheattr);
extern "C" unsigned int pmap_cache_attributes(ppnum_t pn);
#define LV_WIMG_DEFAULT 0x2
#define LV_WIMG_WCOMB   0x6

static void
lv_pages_wimg(IOMemoryDescriptor * m, uint64_t size, unsigned int wimg)
{
	static uint32_t said;

	for (uint64_t off = 0; off < size; off += PAGE_SIZE) {
		IOByteCount len = 0;
		addr64_t pa = m->getPhysicalSegment(off, &len, kIOMemoryMapperNone);

		if (pa == 0) {
			continue;
		}
		unsigned int was = pmap_cache_attributes((ppnum_t) atop_64(pa));
		pmap_set_cache_attributes((ppnum_t) atop_64(pa), wimg);
		if (said < 3 && off == 0) {
			said++;
			IOLog("RedwoodGPU: buffer pages at %#llx: cache attribute %#x -> %#x (now %#x), %llu KB\\n", pa, was, wimg,
			    pmap_cache_attributes((ppnum_t) atop_64(pa)), size >> 10);
		}
	}
}
''')
patch(rg, '''	redwood_gpu_to_memory(memory->getBytesNoCopy(), size);     /* its zeroes into memory, out of the cache */
''', '''	redwood_gpu_to_memory(memory->getBytesNoCopy(), size);     /* its zeroes into memory, out of the cache */
	if (!gGPUCached) {
		lv_pages_wimg(memory, size, LV_WIMG_WCOMB);     /* (mk_gpusmmuwc2.py) */
	}
''')
# give the pages their default attribute back before the memory goes (only ours are write-combined;
# for any other memory the default is what it has: no change)
patch(rg, '''		if (b->memory != NULL) {
			b->memory->release();
		}
		if (b->surface != NULL) {
			b->surface->release();
		}
	}
	b->memory = NULL;''', '''		if (b->memory != NULL) {
			if (!busy && !redwood_gpu_identity() && !gGPUCached && b->surface == NULL) {
				lv_pages_wimg(b->memory, b->size, LV_WIMG_DEFAULT);     /* (mk_gpusmmuwc2.py) */
			}
			b->memory->release();
		}
		if (b->surface != NULL) {
			b->surface->release();
		}
	}
	b->memory = NULL;''')
patch(rg, '''		if (left->memory != NULL) {
			left->memory->release();
		}''', '''		if (left->memory != NULL) {
			if (!redwood_gpu_identity() && !gGPUCached && left->surface == NULL) {
				lv_pages_wimg(left->memory, left->size, LV_WIMG_DEFAULT);       /* (mk_gpusmmuwc2.py) */
			}
			left->memory->release();
		}''')
patch(rg, '''	k->memory->release();
	k->memory = NULL;''', '''	if (!redwood_gpu_identity() && !gGPUCached) {
		lv_pages_wimg(k->memory, k->size, LV_WIMG_DEFAULT);     /* (mk_gpusmmuwc2.py) */
	}
	k->memory->release();
	k->memory = NULL;''')
patch(rg, '''		*options = (redwood_gpu_identity() && OSDynamicCast(IOBufferMemoryDescriptor, b->memory) == NULL) ?
		    kIOMapWriteCombineCache : 0;
		if (!redwood_gpu_identity() && !gGPUCached && b->surface == NULL) {
			*options = kIOMapWriteCombineCache;     /* lavender (mk_gpusmmuwc.py): the program writes past the cache */
		}''', '''		*options = (redwood_gpu_identity() && OSDynamicCast(IOBufferMemoryDescriptor, b->memory) == NULL) ?
		    kIOMapWriteCombineCache : 0;''')
print('ok')
