"""lavender: lv:vmmap also lists the process's GPU buffers (patch 1504, diagnostics).

After Time-lapse and Slo-mo mediaserverd keeps ten big IOKit mappings (32 MB) that are no IOSurface views (lv:vmmap,
run vm1217d). lv:vmmap NAME now also prints the GPU buffers of that process from 256 KB: size, flags, whether the
program mapped it, the surface it stands for, and its first page's physical address (to match the mappings), plus
the kept ones.

usage: python mk_lvgpubufs.py XNU_TREE
"""
import sys

T = sys.argv[1]


def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:70])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)


edit('/iokit/Kernel/arm/RedwoodGPU.cpp', [
    ('''class RedwoodGPUUserClient : public IOUserClient
{
	OSDeclareDefaultStructors(RedwoodGPUUserClient);
''', '''class RedwoodGPUUserClient : public IOUserClient
{
	OSDeclareDefaultStructors(RedwoodGPUUserClient);
	friend void lv_gpu_bufs_one(RedwoodGPUUserClient *uc, task_t t, const char *name);
'''),
    ('''IOReturn
RedwoodGPUUserClient::clientMemoryForType(UInt32 type, IOOptionBits * options, IOMemoryDescriptor ** memory)''',
     '''/* lavender (mk_lvgpubufs.py): the GPU buffers of a client of task t (lv:vmmap) */
static IOService *lv_gpu_service;
void lv_gpu_bufs_one(RedwoodGPUUserClient *uc, task_t t, const char *name);
void
lv_gpu_bufs_one(RedwoodGPUUserClient *uc, task_t t, const char *name)
{
	if (uc->fTask != t || gGPULock == NULL) {
		return;
	}
	uint32_t big = 0, small = 0;
	uint64_t bigb = 0, smallb = 0;
	IOLockLock(gGPULock);
	for (uint32_t i = 0; uc->fBuffers != NULL && i < uc->fBufferCount; i++) {
		const struct gpu_buffer *b = &uc->fBuffers[i];
		if (b->memory == NULL) {
			continue;
		}
		if (b->size < (256u << 10)) {
			small++;
			smallb += b->size;
			continue;
		}
		big++;
		bigb += b->size;
		IOLog("LV GPUBUFS %s: handle %u %llu KB flags %#x%s%s surface %u pa 0x%llx\\n", name, i + 1, b->size >> 10, b->flags,
		    b->seen ? " mapped" : "", b->fence ? " used" : "", b->surface != NULL ? b->surface->id : 0,
		    (uint64_t)b->memory->getPhysicalSegment(0, NULL, kIOMemoryMapperNone));
	}
	uint32_t kept = 0;
	for (uint32_t i = 0; i < GPU_KEPT; i++) {
		const struct gpu_kept *k = &uc->fKept[i];
		if (k->memory == NULL) {
			continue;
		}
		kept++;
		IOLog("LV GPUBUFS %s: kept %llu KB flags %#x pa 0x%llx, the descriptor's retains %d\\n", name, k->size >> 10, k->flags,
		    (uint64_t)k->memory->getPhysicalSegment(0, NULL, kIOMemoryMapperNone), k->memory->getRetainCount());
	}
	IOLog("LV GPUBUFS %s: %u buffers from 256 KB (%llu KB), %u smaller (%llu KB), %u kept (%llu KB)\\n", name, big, bigb >> 10,
	    small, smallb >> 10, kept, uc->fKeptBytes >> 10);
	IOLockUnlock(gGPULock);
}

extern "C" void lv_gpu_bufs(task_t t, const char *name);
void
lv_gpu_bufs(task_t t, const char *name)
{
	if (lv_gpu_service == NULL) {
		return;
	}
	OSIterator *it = lv_gpu_service->getClientIterator();
	if (it == NULL) {
		return;
	}
	OSObject *o;
	while ((o = it->getNextObject()) != NULL) {
		RedwoodGPUUserClient *uc = OSDynamicCast(RedwoodGPUUserClient, o);
		if (uc != NULL) {
			lv_gpu_bufs_one(uc, t, name);
		}
	}
	it->release();
}

IOReturn
RedwoodGPUUserClient::clientMemoryForType(UInt32 type, IOOptionBits * options, IOMemoryDescriptor ** memory)'''),
])
s = open(T + '/iokit/Kernel/arm/RedwoodGPU.cpp', newline='').read()
a = 'RedwoodGPU::start(IOService * provider)\n{\n'
assert s.count(a) == 1, s.count(a)
s = s.replace(a, a + '\tlv_gpu_service_set(this);              /* lavender (mk_lvgpubufs.py) */\n')
a = 'bool\nRedwoodGPU::start(IOService * provider)\n'
assert s.count(a) == 1, s.count(a)
s = s.replace(a, 'static void lv_gpu_service_set(IOService *s);    /* lavender (mk_lvgpubufs.py) */\n\n' + a)
s = s.replace('/* lavender (mk_lvgpubufs.py): the GPU buffers of a client of task t (lv:vmmap) */\nstatic IOService *lv_gpu_service;\n',
              '/* lavender (mk_lvgpubufs.py): the GPU buffers of a client of task t (lv:vmmap) */\nstatic IOService *lv_gpu_service;\nstatic void\nlv_gpu_service_set(IOService *s)\n{\n\tlv_gpu_service = s;\n}\n')
open(T + '/iokit/Kernel/arm/RedwoodGPU.cpp', 'w', newline='').write(s)
edit('/bsd/dev/sweet_usb.c', [
    ('''extern void lv_surf_refs(task_t t, const char *name);  /* SweetSurface.cpp (mk_lvsurfrefs.py) */
''', '''extern void lv_surf_refs(task_t t, const char *name);  /* SweetSurface.cpp (mk_lvsurfrefs.py) */
extern void lv_gpu_bufs(task_t t, const char *name);   /* RedwoodGPU.cpp (mk_lvgpubufs.py) */
'''),
    ('''		lv_surf_refs(proc_task(p), comm);
''', '''		lv_surf_refs(proc_task(p), comm);
		lv_gpu_bufs(proc_task(p), comm);
'''),
])
print('mk_lvgpubufs: ok')
