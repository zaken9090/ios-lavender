"""lavender: two-plane (4:2:0) surfaces are added up too (eagl.c surface_changed), so a texture copied from one
is filled again when its pixels change without a seed move (glplanesum=0: as before, never).

Photos' video view (also the one in Camera) showed a band of four squeezed copies of the picture and a block of
teal stripes over the poster. The poster is a 1080x1920 '420f' surface the app makes; backboardd copied it into
its two textures (luma, chroma) at its first look, while it was still being written (a quarter of the luma and
all of the chroma were zero then), and only a seed move made it copy again. The surface's memory as the kernel
saw it later was the clean picture (DIAG lv:surfdump, run sd1216b). Sums were for one-plane surfaces only.

usage: python patch_planesum.py EAGL_C   (after patch_sumevery.py)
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
static int plane_sum = 1;               /* lavender: boot-arg glplanesum=0 (patch_planesum.py): planes not added up */
''')
sub('''	IOSurfaceRef surface = image->surface;
	size_t size = IOSurfaceGetBytesPerRow(surface) * (size_t)(image->height - 1) +
	    (size_t)image->width * bytes_a_pixel(image->format, image->type);
	const uint8_t *base = IOSurfaceGetBaseAddress(surface);
	uint64_t sum = size, word;

	if (image->looked == e->frames + 1 || base == NULL || IOSurfaceGetPlaneCount(surface) > 0) {
		return false;
	}''', '''	IOSurfaceRef surface = image->surface;
	size_t size = IOSurfaceGetBytesPerRow(surface) * (size_t)(image->height - 1) +
	    (size_t)image->width * bytes_a_pixel(image->format, image->type);
	const uint8_t *base = IOSurfaceGetBaseAddress(surface);
	uint64_t sum = size, word;

	/* lavender (patch_planesum.py): a plane is added up as its own picture */
	if (plane_sum && IOSurfaceGetPlaneCount(surface) > 0 && image->plane < IOSurfaceGetPlaneCount(surface)) {
		size = IOSurfaceGetBytesPerRowOfPlane(surface, image->plane) * (size_t)(image->height - 1) +
		    (size_t)image->width * bytes_a_pixel(image->format, image->type);
		base = IOSurfaceGetBaseAddressOfPlane(surface, image->plane);
		sum = size;
	} else if (IOSurfaceGetPlaneCount(surface) > 0) {
		return false;
	}
	if (image->looked == e->frames + 1 || base == NULL) {
		return false;
	}''')
sub('''		if ((argument = strstr(arguments, "glsumevery=")) != NULL) {     /* lavender: patch_sumevery.py */
''', '''		plane_sum = strstr(arguments, "glplanesum=0") == NULL;          /* lavender: patch_planesum.py */
		if ((argument = strstr(arguments, "glsumevery=")) != NULL) {     /* lavender: patch_sumevery.py */
''')
open(path, 'w', newline='\n').write(s)
print('patch_planesum: ok')
