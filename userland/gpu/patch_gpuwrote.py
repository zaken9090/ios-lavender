"""lavender: eagl names the IOSurfaces it has the GPU draw into (value "lv-gpuw" = 1) - eagl.c.

A target whose frames go into the surface's own memory by the GPU (surface_mirrored: blit_targets) is
written by the GPU, not this CPU. The kernel (xnu 1209, mk_gpuwinval.py) then makes such a surface fresh
for any other task that locks it (waits for the GPU, drops that CPU's cache lines of it), so that the
app snapshots CoreAnimation renders for SpringBoard can go to the GPU as they are (lv_smmu_surf 3)
instead of being read back by glReadPixels every time (55-100 ms a frame on app open / close).
No boot-arg here: the kernel's lv_surf_inval / lv_smmu_surf decide. Frames go to the spare scanout
surfaces (patch_scanout.py) only for the display's surfaces (kernel value "lv-pool"), not for snapshots.

usage: python patch_gpuwrote.py EAGL_C   (run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	glBindTexture(GL_TEXTURE_2D, (GLuint)bound);
	e->shared++;
	return true;
}
''', '''	glBindTexture(GL_TEXTURE_2D, (GLuint)bound);
	e->shared++;
	{
		/* lavender (patch_gpuwrote.py): the GPU writes this surface - the kernel makes it fresh for readers */
		int32_t one = 1;
		CFNumberRef n = CFNumberCreate(NULL, kCFNumberSInt32Type, &one);

		if (n != NULL) {
			IOSurfaceSetValue(surface, CFSTR("lv-gpuw"), n);
			CFRelease(n);
		}
	}
	return true;
}
''')
# (gw2: once kernel-memory targets were mirrored, app snapshots of 1125x2436 went to the spare scanout
# surfaces of patch_scanout.py - meant for the display's - and the snapshots stayed black)
sub('''static GLuint
scan_pick(struct eagl *e, struct image *image)
{
	static uint64_t said;
	int pick = -1;
	uint64_t now = now_us();

	if (!scan_on || image->surface == NULL || image->width < 1000 || image->height < 2000) {
		return 0;
	}
''', '''/* lavender (patch_gpuwrote.py): a surface from the GPU pool - the display's (kernel value "lv-pool", xnu 1209) */
static bool
lv_pool_surface(IOSurfaceRef surface)
{
	static uint32_t ids[16];
	static bool pools[16];
	static unsigned next;
	uint32_t id = IOSurfaceGetID(surface);
	CFTypeRef v;
	bool pool;

	for (unsigned i = 0; i < 16; i++) {
		if (ids[i] == id && id != 0) {
			return pools[i];
		}
	}
	v = IOSurfaceCopyValue(surface, CFSTR("lv-pool"));
	pool = v != NULL && CFGetTypeID(v) == CFBooleanGetTypeID() && CFBooleanGetValue((CFBooleanRef)v);
	if (v != NULL) {
		CFRelease(v);
	}
	if (pool) {             /* (only the display's are kept: the others are asked again, rarely drawn) */
		ids[next] = id;
		pools[next] = pool;
		next = (next + 1) % 16;
	}
	return pool;
}

static GLuint
scan_pick(struct eagl *e, struct image *image)
{
	static uint64_t said;
	int pick = -1;
	uint64_t now = now_us();

	if (!scan_on || image->surface == NULL || image->width < 1000 || image->height < 2000 || !lv_pool_surface(image->surface)) {
		return 0;
	}
''')
open(path, 'w', newline='').write(s)
print('patch_gpuwrote: ok')
