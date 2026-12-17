"""lavender: lv:vmmap names the driver behind each big IOKit mapping (patch 1506, diagnostics).
After the camera is closed mediaserverd keeps ten big IOKit mappings (32 MB, ordinary RAM, all resident) that are
neither IOSurface views (1503) nor GPU buffers it still holds (1504). Every IOConnectMapMemory mapping a program made
into itself sits in its user client's mapping set; one made into another task is held by a port of that task.
lv:vmmap NAME now walks every user client and prints its mappings into that process from 256 KB (class, address,
size, the descriptor's retain count); and each IOConnectMapMemory into another task, and each unmap that found no
memory, is logged (the first 32).
usage: python mk_lvucmaps.py XNU_TREE
"""
import sys
T = sys.argv[1]
def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:70])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)
edit('/iokit/Kernel/IOUserClient.cpp', [
    ('''/* Routine io_connect_map_memory_into_task */
kern_return_t
is_io_connect_map_memory_into_task
''', '''/* lavender (mk_lvucmaps.py): the mappings of every user client into task t, from 256 KB (lv:vmmap) */
void lv_uc_maps(task_t t, const char *name);
void
lv_uc_maps(task_t t, const char *name)
{
	IORegistryIterator *it = IORegistryIterator::iterateOver(gIOServicePlane, kIORegistryIterateRecursively);
	if (it == NULL) {
		return;
	}
	uint32_t n = 0, small = 0;
	uint64_t bytes = 0, smallb = 0;
	IORegistryEntry *e;
	while ((e = it->getNextObject()) != NULL) {
		IOUserClient *uc = OSDynamicCast(IOUserClient, e);
		if (uc == NULL) {
			continue;
		}
		IOLockLock(gIOObjectPortLock);
		if (uc->mappings != NULL) {
			OSCollectionIterator *mi = OSCollectionIterator::withCollection(uc->mappings);
			IOMemoryMap *m;
			while (mi != NULL && (m = OSDynamicCast(IOMemoryMap, mi->getNextObject())) != NULL) {
				if (m->getAddressTask() != t) {
					continue;
				}
				if (m->getLength() < (256u << 10)) {
					small++;
					smallb += m->getLength();
					continue;
				}
				n++;
				bytes += m->getLength();
				IOMemoryDescriptor *md = m->getMemoryDescriptor();
				IOLog("LV UCMAPS %s: %s 0x%llx %llu KB, %s retains %d\\n", name, uc->getMetaClass()->getClassName(),
				    (uint64_t)m->getAddress(), (uint64_t)m->getLength() >> 10,
				    md != NULL ? md->getMetaClass()->getClassName() : "?", md != NULL ? md->getRetainCount() : 0);
			}
			OSSafeReleaseNULL(mi);
		}
		IOLockUnlock(gIOObjectPortLock);
	}
	it->release();
	IOLog("LV UCMAPS %s: %u user-client mappings from 256 KB (%llu KB), %u smaller (%llu KB)\\n", name, n, bytes >> 10,
	    small, smallb >> 10);
}

static uint32_t lv_ucmap_said;          /* lavender (mk_lvucmaps.py) */

/* Routine io_connect_map_memory_into_task */
kern_return_t
is_io_connect_map_memory_into_task
'''),
    ('''	if (map) {
		*address = map->getAddress();
		if (size) {
			*size = map->getSize();
		}

		if (client->sharedInstance
		    || (into_task != current_task())) {
''', '''	if (map) {
		*address = map->getAddress();
		if (size) {
			*size = map->getSize();
		}

		if ((client->sharedInstance || into_task != current_task()) && map->getSize() >= (256u << 10) &&
		    lv_ucmap_said++ < 32) {
			IOLog("LV UCMAPS: %s maps %llu KB (type %u) into another task, held by a port there%s\\n",
			    client->getMetaClass()->getClassName(), (uint64_t)map->getSize() >> 10, memory_type,
			    client->sharedInstance ? " (shared instance)" : "");
		}
		if (client->sharedInstance
		    || (into_task != current_task())) {
'''),
    ('''		} else {
			err = kIOReturnBadArgument;
		}
	}

	return err;
}

kern_return_t
is_io_connect_unmap_memory(''', '''		} else {
			err = kIOReturnBadArgument;
		}
	} else if (lv_ucmap_said++ < 32) {
		IOLog("LV UCMAPS: %s unmap of type %u at 0x%llx: no memory (err 0x%x), the mapping stays\\n",
		    client->getMetaClass()->getClassName(), memory_type, (uint64_t)address, err);
	}

	return err;
}

kern_return_t
is_io_connect_unmap_memory('''),
])
edit('/bsd/dev/sweet_usb.c', [
    ('''extern void lv_gpu_bufs(task_t t, const char *name);   /* RedwoodGPU.cpp (mk_lvgpubufs.py) */
''', '''extern void lv_gpu_bufs(task_t t, const char *name);   /* RedwoodGPU.cpp (mk_lvgpubufs.py) */
extern void lv_uc_maps(task_t t, const char *name);    /* IOUserClient.cpp (mk_lvucmaps.py) */
'''),
    ('''		lv_gpu_bufs(proc_task(p), comm);
''', '''		lv_gpu_bufs(proc_task(p), comm);
		lv_uc_maps(proc_task(p), comm);
'''),
])
print('mk_lvucmaps: ok')
