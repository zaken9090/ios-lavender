"""lavender: the planes of a two-plane 4:2:0 IOSurface drawn from its own memory, no copy (eagl.c, gl_osmesa.c).

CoreAnimation draws the camera's preview (and other '420f' / '420v' frames) from two textures of one IOSurface: the
luma plane as GL_RED_EXT (R8) and the chroma pairs as GL_RG_EXT (R8G8). surface_shared() let only one-plane BGRA
surfaces be the GPU's texture in place; every other surface was copied with glTexImage2D whenever its seed moved.
For the Photo preview (1128x1504, 30 a second) that is 2.5 MB a frame on backboardd's render thread: 10-15 ms when
the phone is idle, 40-90 ms with the Photo pipeline on the Gold cores, and the preview fell to 3 frames a second
(runs jp1215o/p: "tl: long f", "uploads 2 (2538 KB)", glsharewhy "copied ... format").

Now such a plane is handed to glEGLImageTargetTexture2DOES as a description (osmesa-planes.patch): the surface, the
plane's offset from the surface's base address, its rows, size and format. The GPU samples the plane where it is,
as an iPhone's GPU does with a camera frame. When the driver cannot take it (a layout it cannot address) the
texture is copied as before. Boot-arg glplanes=0: copies again.

usage: python patch_planeshare.py WORK_GPU_DIR     (eagl.c after patch_sharewhy.py; gl_osmesa.c, redwood_gl.h)
"""
import sys

d = sys.argv[1]


def patch(name, old, new):
    p = f'{d}/{name}'
    s = open(p, newline='').read()
    assert s.count(old) == 1, (name, old[:70], s.count(old))
    open(p, 'w', newline='\n').write(s.replace(old, new))


patch('redwood_gl.h', '''int redwood_gl_surface_texture(struct redwood_gl *gl, uint32_t surface);
''', '''int redwood_gl_surface_texture(struct redwood_gl *gl, uint32_t surface);

/*
 * lavender (patch_planeshare.py): the same for one plane of a two-plane 8-bit 4:2:0 surface: format 1 R8 (luma),
 * 2 R8G8 (chroma pairs); offset from the surface's base address. 0: not done (copy it).
 */
int redwood_gl_plane_texture(struct redwood_gl *gl, uint32_t surface, uint32_t plane, uint32_t format, uint32_t width,
    uint32_t height, uint32_t offset, uint32_t row_bytes);
''')

patch('gl_osmesa.c', '''int
redwood_gl_surface_texture(struct redwood_gl *gl, uint32_t surface)
{''', '''/* lavender (patch_planeshare.py): what osmesa-planes.patch takes as the image: an address, past 32 bits */
struct lv_plane_desc {
	uint32_t magic;                 /* 'lvpl' */
	uint32_t surface, plane, format;
	uint32_t width, height;
	uint32_t offset, row_bytes;
};

int
redwood_gl_plane_texture(struct redwood_gl *gl, uint32_t surface, uint32_t plane, uint32_t format, uint32_t width,
    uint32_t height, uint32_t offset, uint32_t row_bytes)
{
	static void (*image_target)(unsigned target, void *image);
	static int asked, software;
	struct lv_plane_desc desc = { 0x6c76706c, surface, plane, format, width, height, offset, row_bytes };

	(void)gl;
	if (!asked) {
		const char *renderer = (const char *)glGetString(GL_RENDERER);

		asked = 1;
		image_target = (void (*)(unsigned, void *))OSMesaGetProcAddress("glEGLImageTargetTexture2DOES");
		software = renderer == NULL || strstr(renderer, "softpipe") != NULL || strstr(renderer, "llvmpipe") != NULL;
	}
	if (image_target == NULL || software || ((uintptr_t)&desc >> 32) == 0) {
		return 0;
	}
	while (glGetError() != 0) {
	}
	image_target(GL_TEXTURE_2D, &desc);
	return glGetError() == 0;               /* (waits for a threaded context: desc is read by then) */
}

int
redwood_gl_surface_texture(struct redwood_gl *gl, uint32_t surface)
{''')

patch('eagl.c', '''static bool
surface_shared(struct eagl *e, struct image *image)
{
	IOSurfaceRef surface = image->surface;
''', '''static int plane_share = 1;             /* lavender: boot-arg glplanes=0 (patch_planeshare.py) */

/* lavender (patch_planeshare.py): a plane of a two-plane 8-bit 4:2:0 surface, in place; false: copy it */
static bool
plane_shared(struct eagl *e, struct image *image)
{
	IOSurfaceRef surface = image->surface;
	uint32_t f = IOSurfaceGetPixelFormat(surface), fmt;
	static unsigned told;

	if (!plane_share || !share_surfaces || image->invert || image->alpha_first || image->type != GL_UNSIGNED_BYTE ||
	    (f != 0x34323066 && f != 0x34323076) || IOSurfaceGetPlaneCount(surface) != 2) {
		return false;
	}
	if (image->plane == 0 && image->format == 0x1903) {             /* GL_RED_EXT: luma */
		fmt = 1;
	} else if (image->plane == 1 && image->format == 0x8227) {      /* GL_RG_EXT: chroma pairs */
		fmt = 2;
	} else {
		return false;
	}
	if ((size_t)image->width != IOSurfaceGetWidthOfPlane(surface, image->plane) ||
	    (size_t)image->height != IOSurfaceGetHeightOfPlane(surface, image->plane)) {
		return false;
	}
	uintptr_t base = (uintptr_t)IOSurfaceGetBaseAddress(surface);
	uintptr_t at = (uintptr_t)IOSurfaceGetBaseAddressOfPlane(surface, image->plane);
	size_t row = IOSurfaceGetBytesPerRowOfPlane(surface, image->plane);
	int ok = base != 0 && at >= base && redwood_gl_plane_texture(e->gl, IOSurfaceGetID(surface), image->plane, fmt,
	    (uint32_t)image->width, (uint32_t)image->height, (uint32_t)(at - base), (uint32_t)row);
	if (told < 8) {
		told++;
		say("redwood-gl: plane %u of surface %u ('%c%c%c%c' %dx%d, offset %lu, %zu bytes a row): %s\\n", image->plane,
		    IOSurfaceGetID(surface), (char)(f >> 24), (char)(f >> 16), (char)(f >> 8), (char)f, image->width,
		    image->height, (unsigned long)(at - base), row, ok ? "the GPU's texture in place" : "refused, copied");
	}
	if (!ok) {
		return false;
	}
	image->shared = true;
	e->shared++;
	return true;
}

static bool
surface_shared(struct eagl *e, struct image *image)
{
	IOSurfaceRef surface = image->surface;

	if (plane_shared(e, image)) {           /* lavender: patch_planeshare.py */
		return true;
	}
''')

patch('eagl.c', '''		if ((argument = strstr(arguments, "glsharewhy=")) != NULL) {     /* lavender: patch_sharewhy.py */''',
      '''		plane_share = strstr(arguments, "glplanes=0") == NULL;      /* lavender: patch_planeshare.py */
		if ((argument = strstr(arguments, "glsharewhy=")) != NULL) {     /* lavender: patch_sharewhy.py */''')
print('ok')
