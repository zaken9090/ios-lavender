"""lavender: screenshots (lv:shot) of compressed frames - a linear copy on the kernel's request (eagl glscan=3).

With glscan=3 (patch_scandirect.py) the panel shows a UBWC-compressed scanout surface; the host cannot
read that memory. The kernel (xnu 1220, mk_shotubwc.py) then asks for a linear copy instead of sending
VIG0's memory: a thread of eagl's ("lv-shot", started with the first compressed frame) waits in the
sysctl kern.lv_shot_wait, and on a request copies the scanout surface shown last into a linear IOSurface
of its own (GPU blit through a second GL context that shares the textures; glFinish), then sets the
IOSurface value "lv-shot" on it - the kernel sends that surface. No work at all between shots.

Files: eagl.c (the thread), gl_osmesa.c / redwood_gl.h (redwood_gl_create_shared()).

usage: python patch_scanshot.py GPU_DIR   (after patch_scandirect.py)
"""
import sys

d = sys.argv[1]
NL = chr(92) + 'n'


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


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

e = f'{d}/eagl.c'
patch(e, '''#include <dlfcn.h>
''', '''#include <dlfcn.h>
#include <pthread.h>                    /* lavender: patch_scanshot.py */
''')

patch(e, '''/* a display frame begins on the canvas: a scanout surface the display does not hold becomes the canvas */
static void
scan_rotate(struct eagl *e, struct image *image)
{''', r'''/*
 * lavender (patch_scanshot.py): the thread that makes lv:shot's linear copy of a compressed frame. It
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

/* a display frame begins on the canvas: a scanout surface the display does not hold becomes the canvas */
static void
scan_rotate(struct eagl *e, struct image *image)
{''')

patch(e, '''	canvas_tex = scans[pick].texture;
	scan_cur = pick;
	scan_gen++;
	scan_refb(e, from, canvas_tex);''', '''	if (scan_direct == 2) {
		static bool shot_thread;
		pthread_t t;

		if (!shot_thread && pthread_create(&t, NULL, scan_shot_main, e) == 0) {
			pthread_detach(t);              /* lavender: patch_scanshot.py */
		}
		shot_thread = true;
	}
	canvas_tex = scans[pick].texture;
	scan_cur = pick;
	scan_gen++;
	scan_refb(e, from, canvas_tex);''')
print('ok')
