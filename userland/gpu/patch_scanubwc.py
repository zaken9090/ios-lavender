"""lavender: the scanout surfaces UBWC-compressed - the copy out writes, and the display reads, compressed
(eagl.c, boot-arg glscanubwc=1; default off until measured).

The home screen is DDR-bandwidth bound (DDR 1017 MHz: -35 %). The display fetches the shown scanout surface 60
times a second (1125x2436 linear: ~660 MB/s) and every frame's copy out writes one (~11 MB). With glscanubwc=1
the four scanout surfaces of patch_scanout.py are made in the a5xx UBWC layout (= MDSS RGBA8888_UBWC): Mesa
imports their memory compressed (userland/mesa/osmesa-ubwc-scanout.patch, bit 32 of the image), the surfaces
carry the IOSurface value "lv-ubwc" and the kernel (xnu 1219) has VIG0 fetch them compressed. The canvas stays
CoreAnimation's own texture (UBWC already); only the copy out's destination changes.
lv:shot of such a frame: xnu 1220 asks a thread of eagl's (kern.lv_shot_wait) for a linear copy.

usage: python patch_scanubwc.py GPU_DIR   (last of the eagl patches in userland.yml)
"""
import sys

d = sys.argv[1]
path = f'{d}/eagl.c'
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


def patch(p, old, new):
    global s
    if p == path:
        sub(old, new)
        return
    t = open(p, newline='').read()
    assert t.count(old) == 1, (p, old[:70], t.count(old))
    open(p, 'w', newline=chr(10)).write(t.replace(old, new))


sub('''static int scan_last = -1;
static unsigned scan_copies, scan_none;
''', '''static int scan_last = -1;
static unsigned scan_copies, scan_none;
static int scan_ubwc;                           /* lavender: boot-arg glscanubwc=1 (patch_scanubwc.py) */
extern void *OSMesaGetProcAddress(const char *name);
static void *scan_shot_main(void *arg);
''')
sub('''		scan_on = strstr(arguments, "glscan=0") == NULL;''', '''		scan_on = strstr(arguments, "glscan=0") == NULL;
		scan_ubwc = strstr(arguments, "glscanubwc=1") != NULL;     /* lavender: patch_scanubwc.py */''')

# ---- scan_make: compressed scanout surfaces (glscanubwc=1)
sub('''	scan_number(d, kIOSurfaceWidth, (long)IOSurfaceGetWidth(like));
	scan_number(d, kIOSurfaceHeight, (long)IOSurfaceGetHeight(like));
	scan_number(d, kIOSurfaceBytesPerElement, (long)IOSurfaceGetBytesPerElement(like));
	scan_number(d, kIOSurfaceBytesPerRow, (long)IOSurfaceGetBytesPerRow(like));
	scan_number(d, kIOSurfaceAllocSize, (long)IOSurfaceGetAllocSize(like));
	scan_number(d, kIOSurfacePixelFormat, (long)IOSurfaceGetPixelFormat(like));
	scans[i].surface = IOSurfaceCreate(d);
	CFRelease(d);
	if (scans[i].surface == NULL) {
		return false;
	}
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
	glGenTextures(1, &scans[i].texture);
	glBindTexture(GL_TEXTURE_2D, scans[i].texture);
	ok = redwood_gl_surface_texture(e->gl, IOSurfaceGetID(scans[i].surface));''', '''	/*
	 * lavender (patch_scanubwc.py, glscanubwc=1): compressed - the a5xx UBWC layout, which is MDSS's
	 * RGBA8888_UBWC: flags (1 byte per 16x4 block, pitch align(ceil(w/16), 64), rows align(ceil(h/4), 16),
	 * 4K-aligned) first, then the TILE5_3 colour (pitch align(w, 64) * 4, rows align(h, 16)).
	 */
	size_t w = IOSurfaceGetWidth(like), h = IOSurfaceGetHeight(like);
	size_t flag_size = ((((w + 15) / 16 + 63) & ~(size_t)63) * ((((h + 3) / 4) + 15) & ~(size_t)15) + 4095) & ~(size_t)4095;
	size_t ubwc_size = flag_size + ((w + 63) & ~(size_t)63) * 4 * ((h + 15) & ~(size_t)15);
	bool ubwc = scan_ubwc;

	scan_number(d, kIOSurfaceWidth, (long)w);
	scan_number(d, kIOSurfaceHeight, (long)h);
	scan_number(d, kIOSurfaceBytesPerElement, (long)IOSurfaceGetBytesPerElement(like));
	scan_number(d, kIOSurfaceBytesPerRow, (long)IOSurfaceGetBytesPerRow(like));
	scan_number(d, kIOSurfaceAllocSize, ubwc && ubwc_size > IOSurfaceGetAllocSize(like) ? (long)ubwc_size : (long)IOSurfaceGetAllocSize(like));
	scan_number(d, kIOSurfacePixelFormat, (long)IOSurfaceGetPixelFormat(like));
	scans[i].surface = IOSurfaceCreate(d);
	CFRelease(d);
	if (scans[i].surface == NULL) {
		return false;
	}
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
	glGenTextures(1, &scans[i].texture);
	glBindTexture(GL_TEXTURE_2D, scans[i].texture);
	if (ubwc) {
		static void (*image_target)(unsigned target, void *image);
		int32_t one = 1;
		CFNumberRef n = CFNumberCreate(NULL, kCFNumberSInt32Type, &one);

		/* the flags as the vendor blob leaves new ones (0xff), by the CPU; then the memory as a UBWC texture */
		if (IOSurfaceGetAllocSize(scans[i].surface) >= ubwc_size && IOSurfaceLock(scans[i].surface, 0, NULL) == 0) {
			memset(IOSurfaceGetBaseAddress(scans[i].surface), 0xff, flag_size);
			IOSurfaceUnlock(scans[i].surface, 0, NULL);
		}
		if (n != NULL) {
			IOSurfaceSetValue(scans[i].surface, CFSTR("lv-ubwc"), n);
			CFRelease(n);
		}
		if (image_target == NULL) {
			image_target = (void (*)(unsigned, void *))OSMesaGetProcAddress("glEGLImageTargetTexture2DOES");
		}
		while (glGetError() != 0) {
		}
		ok = image_target != NULL && IOSurfaceGetAllocSize(scans[i].surface) >= ubwc_size;
		if (ok) {
			/* (bit 32 of the image: the surface's memory in the UBWC layout - osmesa-ubwc-scanout.patch) */
			image_target(GL_TEXTURE_2D, (void *)(uintptr_t)((uint64_t)IOSurfaceGetID(scans[i].surface) | 1ull << 32));
			ok = glGetError() == 0;
		}
		say("redwood-gl: scanout surface %u (%zux%zu, %zu bytes): %s''' + NL + '''", IOSurfaceGetID(scans[i].surface), w, h,
		    (size_t)IOSurfaceGetAllocSize(scans[i].surface), ok ? "compressed (UBWC), the canvas draws into it" : "no UBWC texture of it");
	} else
	ok = redwood_gl_surface_texture(e->gl, IOSurfaceGetID(scans[i].surface));''')


# ---- the eagl shot thread for lv:shot of compressed frames (xnu 1220)
patch(f'{d}/redwood_gl.h', '''struct redwood_gl *redwood_gl_create(int version);              /* a context of OpenGL ES 2 or 3; NULL: none to be had */
''', '''struct redwood_gl *redwood_gl_create(int version);              /* a context of OpenGL ES 2 or 3; NULL: none to be had */
struct redwood_gl *redwood_gl_create_shared(int version, struct redwood_gl *share);    /* lavender: ... sharing `share`'s objects */
''')

patch(f'{d}/gl_osmesa.c', '''int
redwood_gl_make_current(struct redwood_gl *gl)
{''', '''/* lavender (patch_scanshot.py): a context that shares textures with `share` (another thread's) */
struct redwood_gl *
redwood_gl_create_shared(int version, struct redwood_gl *share)
{
	const int attributes[] = {
		OSMESA_FORMAT, OSMESA_RGBA, OSMESA_DEPTH_BITS, 0, OSMESA_STENCIL_BITS, 0,
		OSMESA_PROFILE, OSMESA_ES_PROFILE, OSMESA_CONTEXT_MAJOR_VERSION, version, OSMESA_CONTEXT_MINOR_VERSION, 0,
		0
	};
	struct redwood_gl *gl = calloc(1, sizeof(*gl));

	if (gl != NULL && (gl->context = OSMesaCreateContextAttribs(attributes, share != NULL ? share->context : NULL)) == NULL) {
		free(gl);
		gl = NULL;
	}
	return gl;
}

int
redwood_gl_make_current(struct redwood_gl *gl)
{''')

e = path
patch(e, '''#include <dlfcn.h>
''', '''#include <dlfcn.h>
#include <pthread.h>                    /* lavender: patch_scanshot.py */
''')


sub('''static void
scan_name(IOSurfaceRef surface, uint32_t id)
{''', r'''/*
 * lavender (patch_scanubwc.py): the thread that makes lv:shot's linear copy of a compressed frame. It
 * waits in kern.lv_shot_wait (xnu 1220); its context shares the scanout surfaces' textures.
 */
static void *
scan_shot_main(void *arg)
{
	struct eagl *e = arg;
	struct redwood_gl *gl;
	IOSurfaceRef lin = NULL;
	GLuint tex = 0, rd = 0, wr = 0;
	unsigned shots = 0;

	pthread_setname_np("lv-shot");
	if ((gl = redwood_gl_create_shared(3, e->gl)) == NULL) {
		gl = redwood_gl_create_shared(2, e->gl);
	}
	if (gl == NULL || !redwood_gl_make_current(gl)) {
		say("redwood-gl: lv-shot: no context sharing the canvas's textures - shots of compressed frames fail''' + NL + '''");
		return NULL;
	}
	for (;;) {
		int want = 0, i;
		size_t n = sizeof(want);

		if (sysctlbyname("kern.lv_shot_wait", &want, &n, NULL, 0) != 0) {
			say("redwood-gl: lv-shot: no kern.lv_shot_wait (kernel before 1220) - the thread ends''' + NL + '''");
			return NULL;
		}
		i = scan_last;
		if (!want || i < 0 || i > 3 || scans[i].texture == 0) {
			continue;
		}
		if (lin == NULL) {
			IOSurfaceRef like = scans[i].surface;
			CFMutableDictionaryRef dict = CFDictionaryCreateMutable(NULL, 0, &kCFTypeDictionaryKeyCallBacks,
			    &kCFTypeDictionaryValueCallBacks);

			if (dict == NULL) {
				continue;
			}
			scan_number(dict, kIOSurfaceWidth, (long)IOSurfaceGetWidth(like));
			scan_number(dict, kIOSurfaceHeight, (long)IOSurfaceGetHeight(like));
			scan_number(dict, kIOSurfaceBytesPerElement, 4);
			scan_number(dict, kIOSurfaceBytesPerRow, (long)IOSurfaceGetBytesPerRow(like));
			scan_number(dict, kIOSurfaceAllocSize, (long)(IOSurfaceGetBytesPerRow(like) * IOSurfaceGetHeight(like)));
			scan_number(dict, kIOSurfacePixelFormat, (long)IOSurfaceGetPixelFormat(like));
			lin = IOSurfaceCreate(dict);
			CFRelease(dict);
			if (lin == NULL) {
				continue;
			}
			glGenTextures(1, &tex);
			glBindTexture(GL_TEXTURE_2D, tex);
			if (!redwood_gl_surface_texture(gl, IOSurfaceGetID(lin))) {
				say("redwood-gl: lv-shot: no texture of the linear surface''' + NL + '''");
				glDeleteTextures(1, &tex);
				CFRelease(lin);
				lin = NULL;
				tex = 0;
				continue;
			}
			glGenFramebuffers(1, &rd);
			glGenFramebuffers(1, &wr);
		}
		glBindFramebuffer(GL_READ_FRAMEBUFFER, rd);
		glFramebufferTexture2D(GL_READ_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, scans[i].texture, 0);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, wr);
		glFramebufferTexture2D(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0);
		glBlitFramebuffer(0, 0, (GLint)IOSurfaceGetWidth(lin), (GLint)IOSurfaceGetHeight(lin), 0, 0,
		    (GLint)IOSurfaceGetWidth(lin), (GLint)IOSurfaceGetHeight(lin), GL_COLOR_BUFFER_BIT, GL_NEAREST);
		glFinish();
		{
			int32_t one = 1;
			CFNumberRef num = CFNumberCreate(NULL, kCFNumberSInt32Type, &one);

			if (num != NULL) {
				IOSurfaceSetValue(lin, CFSTR("lv-shot"), num);     /* (the kernel sends this surface) */
				CFRelease(num);
			}
		}
		if (shots++ < 3) {
			say("redwood-gl: lv-shot: scanout surface %u copied linear into surface %u for the shot''' + NL + '''",
			    IOSurfaceGetID(scans[i].surface), IOSurfaceGetID(lin));
		}
	}
	return NULL;
}

static void
scan_name(IOSurfaceRef surface, uint32_t id)
{''')

# ---- start the thread with the first compressed scanout surface
sub('''		say("redwood-gl: scanout surface %u (%zux%zu, %zu bytes): %s''' + NL + '''", IOSurfaceGetID(scans[i].surface), w, h,''', '''		if (ok) {
			static bool shot_thread;
			pthread_t t;

			if (!shot_thread && pthread_create(&t, NULL, scan_shot_main, e) == 0) {
				pthread_detach(t);      /* lavender: patch_scanubwc.py */
			}
			shot_thread = true;
		}
		say("redwood-gl: scanout surface %u (%zux%zu, %zu bytes): %s''' + NL + '''", IOSurfaceGetID(scans[i].surface), w, h,''')

open(path, 'w', newline=chr(10)).write(s)
print('ok')
