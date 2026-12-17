"""lavender: lv:vmmap also lists the surfaces the process holds (patch 1503, diagnostics).

After the camera is closed mediaserverd keeps ten big IOKit mappings (32 MB, ordinary RAM, all resident: run vm1217c).
Are they surfaces iOS still holds, or views the kernel never took back? lv:vmmap NAME now also prints, for each
IOSurface client of that process, every view it holds from 256 KB: surface id, size, format, creator, the view's
count and use counts, the surface's retain count; and the number of small views and zombies.

usage: python mk_lvsurfrefs.py XNU_TREE
"""
import sys

T = sys.argv[1]


def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:70])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)


edit('/iokit/Kernel/arm/SweetSurface.cpp', [
    ('''	IOLog("SWEET SURF: IOCoreSurfaceRoot registered\\n");''', '''	IOLog("SWEET SURF: IOCoreSurfaceRoot registered\\n");
	lv_surf_root = this;                    /* lavender (mk_lvsurfrefs.py) */'''),
    ('''class IOSurfaceRootUserClient : public IOUserClient {
	OSDeclareDefaultStructors(IOSurfaceRootUserClient);
''', '''class IOSurfaceRootUserClient : public IOUserClient {
	OSDeclareDefaultStructors(IOSurfaceRootUserClient);
	friend void lv_surf_refs_one(IOSurfaceRootUserClient *uc, task_t t, const char *name);
'''),
])
# the root pointer and the dump, before the root's start
s = open(T + '/iokit/Kernel/arm/SweetSurface.cpp', newline='').read()
a = 'bool\nIOCoreSurfaceRoot::start(IOService *provider)\n'
assert s.count(a) == 1, s.count(a)
s = s.replace(a, '/* lavender (mk_lvsurfrefs.py) */\nstatic IOService *lv_surf_root;\n\n' + a)
a = 'IOReturn\nIOSurfaceRootUserClient::trapDetach('
assert s.count(a) == 1
s = s.replace(a, '''/* lavender (mk_lvsurfrefs.py): the views a client of task t holds (lv:vmmap) */
void lv_surf_refs_one(IOSurfaceRootUserClient *uc, task_t t, const char *name);
void
lv_surf_refs_one(IOSurfaceRootUserClient *uc, task_t t, const char *name)
{
	if (uc->fTask != t || uc->fLock == NULL) {
		return;
	}
	uint32_t small = 0, big = 0;
	uint64_t bigb = 0;
	IOLockLock(uc->fLock);
	for (unsigned i = 0; uc->fRefs != NULL && i < uc->fRefs->getCount(); i++) {
		SweetSurfaceRef *r = OSDynamicCast(SweetSurfaceRef, uc->fRefs->getObject(i));
		SweetSurface *s = r != NULL ? r->surface : NULL;
		if (s == NULL) {
			continue;
		}
		if (s->allocSize < 256 * 1024) {
			small++;
			continue;
		}
		big++;
		bigb += s->allocSize;
		const uint32_t f = s->pixelFormat;
		IOLog("LV SURFREFS %s: surface %u %ux%u '%c%c%c%c' %u KB by %s: view count %u use %u %u, retains %d%s%s\\n", name, s->id,
		    s->width, s->height, (char)(f >> 24), (char)(f >> 16), (char)(f >> 8), (char)f, s->allocSize >> 10,
		    s->creator[0] ? s->creator : "?", r->count, r->use[0], r->use[1], s->getRetainCount(),
		    r->detached ? " detached" : "", s->gpuPool ? " pool" : "");
	}
	IOLog("LV SURFREFS %s: %u views from 256 KB (%llu KB), %u smaller, %u zombies\\n", name, big, bigb >> 10, small,
	    uc->fZombies != NULL ? uc->fZombies->getCount() : 0);
	IOLockUnlock(uc->fLock);
}

extern "C" void lv_surf_refs(task_t t, const char *name);
void
lv_surf_refs(task_t t, const char *name)
{
	if (lv_surf_root == NULL) {
		return;
	}
	OSIterator *it = lv_surf_root->getClientIterator();
	if (it == NULL) {
		return;
	}
	OSObject *o;
	while ((o = it->getNextObject()) != NULL) {
		IOSurfaceRootUserClient *uc = OSDynamicCast(IOSurfaceRootUserClient, o);
		if (uc != NULL) {
			lv_surf_refs_one(uc, t, name);
		}
	}
	it->release();
}

''' + a)
open(T + '/iokit/Kernel/arm/SweetSurface.cpp', 'w', newline='').write(s)
edit('/bsd/dev/sweet_usb.c', [
    ('''extern void lv_vmmap_iokit(vm_map_t map, const char *name);
''', '''extern void lv_vmmap_iokit(vm_map_t map, const char *name);
extern void lv_surf_refs(task_t t, const char *name);  /* SweetSurface.cpp (mk_lvsurfrefs.py) */
'''),
    ('''		lv_vmmap_iokit(get_task_map(proc_task(p)), comm);
''', '''		lv_vmmap_iokit(get_task_map(proc_task(p)), comm);
		lv_surf_refs(proc_task(p), comm);
'''),
])
print('mk_lvsurfrefs: ok')
