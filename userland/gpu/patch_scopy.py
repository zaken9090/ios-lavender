"""lavender: a steady shown IOSurface is sampled from a compressed copy of eagl's (eagl.c, boot-arg glscopy=1).

The home screen is DDR-bandwidth bound. A texture CoreAnimation shows from an IOSurface's own memory (shared,
texImageIOSurface) is read linear, uncompressed, every frame - in the app switcher each card's snapshot
(787x1705 BGRA) is sampled by four draws a frame (programs 45 / 95 / 51 / 53, trace swt1), and the switcher
needs ~17.7 ms of GPU a frame, just over a period (so 30 fps).

With glscopy=1 such a texture - shared, shown (not a target), 8-bit BGRA, 256x256 or more - whose surface seed
has not moved for 8 binds gets a texture of eagl's own of its size (made with glTexImage2D, so Mesa gives it
UBWC) and a GPU copy of the surface (again whenever the seed moves and stays). Around each draw of CoreAnimation's
(the plain path, not vibrant groups) the copy is bound in its place on the units that have it, with the
original's filter / wrap parameters, and the original is bound back after the draw: every other call -
texImageIOSurface, parameters, uploads - sees CoreAnimation's own texture. Up to 24 copies, 160 MB.

Line a second: "redwood-gl: scopy: N draws used a copy, C copies made (K MB held)".

usage: python patch_scopy.py EAGL_C   (last of the eagl patches in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	uint32_t plane, seed;
	GLsizei width, height;
};''', '''	uint32_t plane, seed;
	GLsizei width, height;
	GLuint scopy;                   /* lavender (patch_scopy.py): a compressed copy of a steady shown surface */
	uint32_t scopy_seed, seen_seed; /* ... the seed it holds, the seed seen at the last bind */
	unsigned steady;                /* ... binds in a row with that seed */
};''')

# ---- forget: the copy goes too
sub('''	canvas_drop(texture);                   /* lavender: patch_canvas.py */
	if (image != NULL) {
		if (image->mirror != 0) {
			glDeleteTextures(1, &image->mirror);
		}''', '''	canvas_drop(texture);                   /* lavender: patch_canvas.py */
	if (image != NULL) {
		if (image->scopy != 0) {
			scopy_drop(image);              /* lavender: patch_scopy.py */
		}
		if (image->mirror != 0) {
			glDeleteTextures(1, &image->mirror);
		}''')

sub('''static void
image_forget(struct eagl *e, GLuint texture)
{''', '''/* lavender (patch_scopy.py): boot-arg glscopy=1, the copies held */
static int scopy_on;
static unsigned scopy_count, scopy_draws, scopy_made;
static size_t scopy_bytes;

static void
scopy_drop(struct image *image)
{
	glDeleteTextures(1, &image->scopy);
	image->scopy = 0;
	scopy_count--;
	scopy_bytes -= (size_t)image->width * (size_t)image->height * 4;
}

static void
image_forget(struct eagl *e, GLuint texture)
{''')

# ---- the bind: watch the seed
sub('''	if (target == GL_TEXTURE_2D && e->unit < 8) {
		e->bound[e->unit] = texture;
	}
	if (texture != 0 && e->image_count != 0 && (image = image_of(e, texture)) != NULL && !image->shared &&''', '''	if (target == GL_TEXTURE_2D && e->unit < 8) {
		e->bound[e->unit] = texture;
	}
	if (scopy_on && texture != 0 && e->image_count != 0 && (image = image_of(e, texture)) != NULL && image->shared &&
	    !image->target && image->surface != NULL) {
		uint32_t seed = IOSurfaceGetSeed(image->surface);       /* lavender: patch_scopy.py */

		if (seed != image->seen_seed) {
			image->seen_seed = seed;
			image->steady = 0;
		} else if (image->steady < 1000) {
			image->steady++;
		}
	}
	if (texture != 0 && e->image_count != 0 && (image = image_of(e, texture)) != NULL && !image->shared &&''')

# ---- around a plain draw: the copies in place
sub('''static void
my_glClear(void *context, GLbitfield mask)
{''', '''/*
 * lavender (patch_scopy.py): before a draw, the units whose texture is a steady shown surface get its
 * compressed copy (made or refreshed here); a bit a unit changed. scopy_end() binds the originals back.
 */
static unsigned
scopy_begin(struct eagl *e)
{
	static uint64_t said;
	unsigned changed = 0;
	uint64_t now;

	if (!scopy_on || e->image_count == 0) {
		return 0;
	}
	for (unsigned u = 0; u < 8; u++) {
		struct image *image = e->bound[u] != 0 ? image_of(e, e->bound[u]) : NULL;
		GLint par[4];
		static const GLenum names[4] = { 0x2801, 0x2800, 0x2802, 0x2803 };      /* min, mag, wrap s, wrap t */

		if (image == NULL || !image->shared || image->target || image->surface == NULL || image->steady < 8 ||
		    image->format != GL_BGRA || image->type != GL_UNSIGNED_BYTE || image->invert || image->alpha_first ||
		    (size_t)image->width * (size_t)image->height < 256 * 256 || image->seen_seed != IOSurfaceGetSeed(image->surface)) {
			continue;
		}
		if (image->scopy == 0) {
			size_t bytes = (size_t)image->width * (size_t)image->height * 4;
			GLint bound = 0;

			if (scopy_count >= 24 || scopy_bytes + bytes > (160u << 20)) {
				continue;
			}
			glActiveTexture(0x84c0 + u);            /* GL_TEXTURE0 */
			glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
			glGenTextures(1, &image->scopy);
			(glBindTexture)(GL_TEXTURE_2D, image->scopy);
			glTexImage2D(GL_TEXTURE_2D, 0, GL_BGRA, image->width, image->height, 0, GL_BGRA, GL_UNSIGNED_BYTE, NULL);
			(glBindTexture)(GL_TEXTURE_2D, (GLuint)bound);
			image->scopy_seed = image->seen_seed - 1;       /* (to be copied below) */
			scopy_count++;
			scopy_bytes += bytes;
		}
		if (image->scopy_seed != image->seen_seed) {
			GLboolean mask[4] = { 1, 1, 1, 1 };

			glGetBooleanv(0x0c23, mask);            /* GL_COLOR_WRITEMASK */
			glColorMask(1, 1, 1, 1);
			canvas_blit(e, image->texture, image->scopy, image->width, image->height);
			glColorMask(mask[0], mask[1], mask[2], mask[3]);
			image->scopy_seed = image->seen_seed;
			scopy_made++;
		}
		glActiveTexture(0x84c0 + u);
		for (unsigned i = 0; i < 4; i++) {
			par[i] = 0;
			glGetTexParameteriv(GL_TEXTURE_2D, names[i], &par[i]);
		}
		(glBindTexture)(GL_TEXTURE_2D, image->scopy);
		for (unsigned i = 0; i < 4; i++) {
			if (par[i] != 0) {
				glTexParameteri(GL_TEXTURE_2D, names[i], par[i]);
			}
		}
		changed |= 1u << u;
	}
	if (changed != 0) {
		glActiveTexture(0x84c0 + (e->unit < 8 ? e->unit : 0));
		scopy_draws++;
	}
	now = now_us();
	if (now - said >= 1000000) {
		if (said != 0 && (scopy_draws | scopy_made) != 0) {
			say("redwood-gl: scopy: %u draws used a copy, %u copies made (%zu MB held)''' + NL + '''", scopy_draws, scopy_made,
			    scopy_bytes >> 20);
		}
		said = now;
		scopy_draws = scopy_made = 0;
	}
	return changed;
}

static void
scopy_end(struct eagl *e, unsigned changed)
{
	if (changed == 0) {
		return;
	}
	for (unsigned u = 0; u < 8; u++) {
		if (changed >> u & 1) {
			glActiveTexture(0x84c0 + u);
			glBindTexture(GL_TEXTURE_2D, e->bound[u]);
		}
	}
	glActiveTexture(0x84c0 + (e->unit < 8 ? e->unit : 0));
}

static void
my_glClear(void *context, GLbitfield mask)
{''')

for call in ['glDrawElements(mode, count, type, indices);', 'glDrawArrays(mode, first, count);']:
    sub('''		plain = plain_draw_begin(e, enabled);
		''' + call + '''
		if (plain) {''', '''		plain = plain_draw_begin(e, enabled);
		{
			unsigned scopied = scopy_begin(e);      /* lavender: patch_scopy.py */

			''' + call + '''
			scopy_end(e, scopied);
		}
		if (plain) {''')

sub('''		zero_on = strstr(arguments, "glzero=0") == NULL;        /* lavender: patch_zero.py */''',
    '''		zero_on = strstr(arguments, "glzero=0") == NULL;        /* lavender: patch_zero.py */
		scopy_on = strstr(arguments, "glscopy=1") != NULL;      /* lavender: patch_scopy.py */''')

sub('''static int scan_last = -1;''', '''static int scan_last = -1;
extern void glGetBooleanv(GLenum pname, GLboolean *data);       /* lavender: patch_scopy.py */''')

open(path, 'w', newline='\n').write(s)
print('ok')
