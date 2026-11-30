"""lavender: a target IOSurface the GPU writes into (mirrored) starts with the surface's pixels by a GPU
copy, not a CPU sum + upload (eagl.c, boot-arg glattachblit=0: as before).

-attachImage fills a new target's own texture with what the surface holds: surface_changed() adds the
surface up and surface_to_texture() uploads it - for a full-screen app snapshot (1125x2436, 11 MB) 30-50 ms
of backboardd's frame (runs gw3: "attach" in the long-frame lines, patch_longframe.py). With the
surface mirrored (xnu 1209: kernel-memory targets go to the GPU as they are), its memory is a texture
already (image->mirror): one blit from it into the target's texture (upside down when the target is drawn
so, as target_to_surface() copies the other way) does the same on the GPU. The sum is not needed for a
target that is not client memory (frame_begin refills only wrapped targets by their sums). Not for the
display's own surfaces (kernel value "lv-pool"): with those too (run gw4) the screen stopped after 3 s.

usage: python patch_attachblit.py EAGL_C   (after patch_gpuwrote.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static bool
surface_mirrored(struct eagl *e, struct image *image)
{''', '''static int attach_blit = 1;             /* lavender: boot-arg glattachblit=0 (patch_attachblit.py) */
static bool lv_pool_surface(IOSurfaceRef surface);     /* patch_gpuwrote.py */

/*
 * lavender (patch_attachblit.py): a mirrored target's texture gets the surface's pixels by the GPU - storage
 * of its size, then one blit from the mirror (the surface's memory) - instead of a CPU sum and upload.
 */
static bool
mirror_to_texture(struct eagl *e, struct image *image)
{
	GLint read = 0, draw = 0, bound = 0;
	GLboolean boxed;

	if (!attach_blit || image->mirror == 0 || image->wrapped || image->texture == 0 || image->to != GL_TEXTURE_2D ||
	    lv_pool_surface(image->surface)) {
		return false;   /* (the display's own surfaces as before: gw4, with them too, the screen stopped in 3 s) */
	}
	if (memo_on) {
		memo_tex_writing(e, image->texture, MEMO_W_IOSURFACE);  /* lavender: patch_memo.py */
	}
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
	glBindTexture(GL_TEXTURE_2D, image->texture);
	glTexImage2D(GL_TEXTURE_2D, 0, (GLint)internal_format(image->internal, image->format), image->width, image->height, 0,
	    image->format, image->type, NULL);
	glBindTexture(GL_TEXTURE_2D, (GLuint)bound);
	glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &read);
	glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
	if (e->reader == 0) {
		glGenFramebuffers(1, &e->reader);
	}
	if (e->writer == 0) {
		glGenFramebuffers(1, &e->writer);
	}
	glBindFramebuffer(GL_READ_FRAMEBUFFER, e->reader);
	glFramebufferTexture2D(GL_READ_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, image->mirror, 0);
	glBindFramebuffer(GL_DRAW_FRAMEBUFFER, e->writer);
	glFramebufferTexture2D(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, image->texture, 0);
	boxed = glIsEnabled(GL_SCISSOR_TEST);
	glDisable(GL_SCISSOR_TEST);
	glBlitFramebuffer(0, 0, image->width, image->height, 0, image->invert ? image->height : 0, image->width,
	    image->invert ? 0 : image->height, GL_COLOR_BUFFER_BIT, GL_NEAREST);
	if (boxed) {
		glEnable(GL_SCISSOR_TEST);
	}
	glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
	glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
	image->seed = IOSurfaceGetSeed(image->surface);
	return true;
}

static bool
surface_mirrored(struct eagl *e, struct image *image)
{''')

sub('''	began = now_us();
	if (surface_mirrored(e, image) || !surface_shared(e, image)) {
		surface_changed(e, image);              /* (what it adds up to now) */
		surface_to_texture(e, image);
	}
''', '''	began = now_us();
	if (surface_mirrored(e, image) || !surface_shared(e, image)) {
		if (!mirror_to_texture(e, image)) {     /* lavender: patch_attachblit.py - the GPU copies a mirrored one */
			surface_changed(e, image);      /* (what it adds up to now) */
			surface_to_texture(e, image);
		}
	}
''')

sub('''		canvas_on = strstr(arguments, "glcanvas=0") == NULL;    /* lavender: patch_canvas.py */
''', '''		canvas_on = strstr(arguments, "glcanvas=0") == NULL;    /* lavender: patch_canvas.py */
		attach_blit = strstr(arguments, "glattachblit=0") == NULL;      /* lavender: patch_attachblit.py */
''')
open(path, 'w', newline='').write(s)
print('patch_attachblit: ok')
