"""lavender: an attached surface somebody else draws into is copied again when its seed has moved - eagl.c.

A surface that comes through -texImageIOSurface (CoreAnimation: a layer's contents that are an IOSurface) was taken
for a target of this context: its texture, when it is not the surface's own memory, was filled once at the attach
and never again (only the "wrapped" pictures were added up). A surface another process draws into with the GPU -
LVMetal: Pride's poster frames - is attached while it is still empty, so the layer stayed black for good. Such a
surface's seed moves when a frame is done (LVMetal locks and unlocks it after the commit, as eagl does for the
surfaces it draws into); a target that nothing has been drawn into here is now copied again when its seed differs
from the one at the last copy. Boot-arg glseedtarget=0: as before.

usage: python patch_seedtarget.py EAGL_C   (run by .github/workflows/userland.yml, after patch_sumevery.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static unsigned sum_every = 30;         /* lavender: boot-arg glsumevery=N (patch_sumevery.py): frames between sums */
''', '''static unsigned sum_every = 30;         /* lavender: boot-arg glsumevery=N (patch_sumevery.py): frames between sums */
static int seed_target = 1;             /* lavender: boot-arg glseedtarget=0 (patch_seedtarget.py) */
''')
sub('''	    (!image->target ? IOSurfaceGetSeed(image->surface) != image->seed || surface_changed(e, image) :
	    image->wrapped && !image->painted && surface_changed(e, image))) {
		surface_to_texture(e, image);
	}''', '''	    (!image->target ? IOSurfaceGetSeed(image->surface) != image->seed || surface_changed(e, image) :
	    !image->painted && ((image->wrapped && surface_changed(e, image)) ||
	    /* lavender (patch_seedtarget.py): drawn into by somebody else, who moved the seed */
	    (seed_target && IOSurfaceGetSeed(image->surface) != image->seed)))) {
		surface_to_texture(e, image);
	}''')
sub('''		if ((argument = strstr(arguments, "glsumevery=")) != NULL) {     /* lavender: patch_sumevery.py */
''', '''		seed_target = strstr(arguments, "glseedtarget=0") == NULL;      /* lavender: patch_seedtarget.py */
		if ((argument = strstr(arguments, "glsumevery=")) != NULL) {     /* lavender: patch_sumevery.py */
''')
# (diagnostic, boot-arg glseedtarget=2: each attach of a surface another process's GPU draws into is logged)
sub('''	if (attached++ < 24) {
		say("redwood-gl: -attachImage: texture %d is IOSurface %u''', '''	if (seed_target == 2) {
		CFTypeRef gw = IOSurfaceCopyValue(surface, CFSTR("lv-gpuw"));
		static int told;

		if (gw != NULL && told++ < 40) {
			say("redwood-gl: -attachImage: IOSurface %u (drawn by a GPU user) as texture %d, seed %u%s\\n",
			    IOSurfaceGetID(surface), texture, IOSurfaceGetSeed(surface), image->shared ? ": its memory" :
			    image->mirror != 0 ? ": mirrored" : ": a copy");
		}
		if (gw != NULL) {
			CFRelease(gw);
		}
	}
	if (attached++ < 24) {
		say("redwood-gl: -attachImage: texture %d is IOSurface %u''')
sub('''		seed_target = strstr(arguments, "glseedtarget=0") == NULL;      /* lavender: patch_seedtarget.py */
''', '''		seed_target = strstr(arguments, "glseedtarget=0") == NULL;      /* lavender: patch_seedtarget.py */
		seed_target = strstr(arguments, "glseedtarget=2") != NULL ? 2 : seed_target;
''')
open(path, 'w', newline='\n').write(s)
print('ok')
