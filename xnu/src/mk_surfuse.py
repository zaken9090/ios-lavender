"""lavender: IOSurface use counts (patch 1308).

The home screen's wallpaper came out as a mosaic once 1305 let multi-plane surfaces decode: some
of its 512x512 tiles black, others showing parts of other tiles, cut along the HEVC block grid.
The wallpaper is a tiled HEIC; CMPhoto decodes the tiles one after another into pixel buffers from
a CVPixelBufferPool and copies each into the canvas. A pool hands a buffer out again only when
its IOSurface is not in use (IOSurfaceIsInUse); a CVPixelBuffer bumps its surface's use count
while it lives, and so do the readers it is passed to. The use count is the kernel's: the
framework counts per client and traps (0: increment, 1: decrement; surface id, category) on its
0->1 and 1->0, and IOSurfaceIsInUse reads the global count, u32 per category, at +0x18 of the
surface's state page. SweetSurface accepted both traps and counted nothing, so every surface was
"not in use": the pool gave a tile's buffer to the next tile while the first one was still being
read, and the next decode wrote over it.

Now each task's view of a surface counts its increments per category, the state page holds the
sum over all views, and a view that is released or whose task goes away takes its counts back.
Boot-arg lv_surf_usecount=0: the traps count nothing again, as before.

usage: python mk_surfuse.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''#define SWEET_SURFACE_STATE_SEED        0xc     /* u32 in the state page */
''', '''#define SWEET_SURFACE_STATE_SEED        0xc     /* u32 in the state page */
#define SWEET_SURFACE_STATE_USE         0x18    /* lavender (mk_surfuse.py): u32 use count per category (2) */
''')

sub('''	bool          released;     /* released: only its state page stays mapped (fZombies) */

	bool init() APPLE_KEXT_OVERRIDE { detached = false; released = false; return OSObject::init(); }''',
    '''	bool          released;     /* released: only its state page stays mapped (fZombies) */
	uint32_t      use[2];       /* lavender (mk_surfuse.py): this view's part of the use count, per category */

	bool init() APPLE_KEXT_OVERRIDE { detached = false; released = false; use[0] = use[1] = 0; return OSObject::init(); }''')

sub('''OSDefineMetaClassAndStructors(SweetSurfaceRef, OSObject);

void
SweetSurfaceRef::free()
{''', '''OSDefineMetaClassAndStructors(SweetSurfaceRef, OSObject);

/* lavender (mk_surfuse.py): a view going away takes its part of the surface's use count back */
static void
lv_use_drop(SweetSurfaceRef *ref)
{
	if (ref->surface == NULL || ref->surface->state == NULL) {
		return;
	}
	uint8_t *st = (uint8_t *)ref->surface->state->getBytesNoCopy();
	for (int c = 0; c < 2; c++) {
		if (ref->use[c] != 0) {
			OSAddAtomic(-(SInt32)ref->use[c], (volatile SInt32 *)(st + SWEET_SURFACE_STATE_USE + 4 * c));
			ref->use[c] = 0;
		}
	}
}

void
SweetSurfaceRef::free()
{''')

sub('''	OSSafeReleaseNULL(data);
	OSSafeReleaseNULL(state);
	if (surface != NULL) {
		if (!released) {''', '''	lv_use_drop(this);      /* lavender: mk_surfuse.py */
	OSSafeReleaseNULL(data);
	OSSafeReleaseNULL(state);
	if (surface != NULL) {
		if (!released) {''')

sub('''	IOReturn trapUseCount(void *id, void *category, void *, void *, void *, void *);
''', '''	IOReturn trapUseCount(void *id, void *category, void *, void *, void *, void *);
	IOReturn trapUseInc(void *id, void *category, void *, void *, void *, void *);     /* lavender: mk_surfuse.py */
	IOReturn trapUseDec(void *id, void *category, void *, void *, void *, void *);
	IOReturn useCount(uint32_t id, uint32_t category, int delta);
''')

sub('''IOReturn
IOSurfaceRootUserClient::trapUseCount(__unused void *id, __unused void *category,
    void *, void *, void *, void *)
{
	return kIOReturnSuccess;
}
''', '''IOReturn
IOSurfaceRootUserClient::trapUseCount(__unused void *id, __unused void *category,
    void *, void *, void *, void *)
{
	return kIOReturnSuccess;
}

/*
 * lavender (mk_surfuse.py): the framework traps on its client's use count going 0->1 (increment) and
 * 1->0 (decrement). The view of the surface in this task counts them; the state page holds the sum
 * over all views, which IOSurfaceIsInUse reads (CVPixelBufferPool reuses only surfaces not in use).
 */
static uint32_t lv_use_on = 99, lv_use_told;

IOReturn
IOSurfaceRootUserClient::useCount(uint32_t id, uint32_t category, int delta)
{
	if (lv_use_on == 99) {
		lv_use_on = 1;
		(void)PE_parse_boot_argn("lv_surf_usecount", &lv_use_on, sizeof(lv_use_on));
		IOLog("SWEET SURF: use counts %s (lv_surf_usecount)\\n", lv_use_on ? "on" : "off");
	}
	if (!lv_use_on) {
		return kIOReturnSuccess;
	}
	if (category >= 2) {
		return kIOReturnBadArgument;
	}
	IOLockLock(fLock);
	SweetSurfaceRef *ref = findRef(id, NULL);
	if (ref == NULL) {
		ref = findRef(id, NULL, true);
	}
	if (ref == NULL || ref->surface == NULL || ref->surface->state == NULL) {
		IOLockUnlock(fLock);
		return kIOReturnNotFound;
	}
	volatile SInt32 *global = (volatile SInt32 *)((uint8_t *)ref->surface->state->getBytesNoCopy() +
	    SWEET_SURFACE_STATE_USE + 4 * category);
	bool odd = false;
	if (delta > 0) {
		ref->use[category]++;
		OSIncrementAtomic(global);
	} else if (ref->use[category] != 0) {
		ref->use[category]--;
		OSDecrementAtomic(global);
	} else {
		odd = true;
	}
	IOLockUnlock(fLock);
	if (odd && lv_use_told++ < 8) {
		IOLog("SWEET SURF: use count decrement without increment: surface %u category %u\\n", id, category);
	}
	return kIOReturnSuccess;
}

IOReturn
IOSurfaceRootUserClient::trapUseInc(void *id, void *category, void *, void *, void *, void *)
{
	return useCount((uint32_t)(uintptr_t)id, (uint32_t)(uintptr_t)category, 1);
}

IOReturn
IOSurfaceRootUserClient::trapUseDec(void *id, void *category, void *, void *, void *, void *)
{
	return useCount((uint32_t)(uintptr_t)id, (uint32_t)(uintptr_t)category, -1);
}
''')

sub('''		OSSafeReleaseNULL(ref->data);
		sweet_surface_put(ref->surface);''', '''		lv_use_drop(ref);       /* lavender: mk_surfuse.py */
		OSSafeReleaseNULL(ref->data);
		sweet_surface_put(ref->surface);''')

sub('''	[kSweetSurfaceTrapIncrementUse]  = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapUseCount },
	[kSweetSurfaceTrapDecrementUse]  = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapUseCount },''',
    '''	[kSweetSurfaceTrapIncrementUse]  = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapUseInc },      /* lavender: mk_surfuse.py */
	[kSweetSurfaceTrapDecrementUse]  = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapUseDec },''')

open(path, 'w', newline='\n').write(s)
print('ok')
