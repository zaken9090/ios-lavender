"""lavender: glzero=2 - a big empty texture is zeroed by a GPU clear, not by an upload of zeros (eagl.c).

patch_zero.py gives every texture made with no pixels a buffer of zeros to upload (CoreAnimation's blurs sample
a little past what they draw into scratch textures; on iOS a new texture is zeros). The App Library, the
switcher, the Notification Center blur through a new full-screen texture (1127x2438) every frame: an 11 MB CPU
copy into Mesa's staging memory and a blit, every frame (scenes run sc1: 32-40 fps there; the home screen is
DDR-bandwidth bound). With glzero=2 a texture of 256x256 or more in 8-bit RGBA / BGRA is made with NULL and
cleared to zero through a framebuffer of eagl's (a UBWC clear writes almost nothing); smaller ones as before.
(A glClear zeroing hung the GPU on 2026-11-27, run z1 - before the bank-bit mismatch behind those hangs was
fixed, xnu 1187.)

usage: python patch_zeroclear.py EAGL_C   (after patch_zero.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int zero_on = 1;
static unsigned zero_count;''', '''static int zero_on = 1;                 /* lavender: 2 = big ones cleared by the GPU (patch_zeroclear.py) */
static unsigned zero_count, zero_cleared;
extern void glGetBooleanv(GLenum pname, GLboolean *data);
extern void glGetFloatv(GLenum pname, GLfloat *data);''')

sub('''	if (zero_on && pixels == NULL && target == GL_TEXTURE_2D && level == 0) {
		pixels = zero_pixels(width, height, format, type);      /* lavender: patch_zero.py */
	}
	glTexImage2D(target, level, (GLint)internal_format((GLenum)internal, format), width, height, border, format, type, pixels);''',
    '''	/* lavender (patch_zeroclear.py): glzero=2 - a big empty 8-bit colour texture zeroed by a GPU clear */
	bool gpu_zero = zero_on == 2 && pixels == NULL && target == GL_TEXTURE_2D && level == 0 &&
	    (size_t)width * (size_t)height >= 256 * 256 && type == GL_UNSIGNED_BYTE && (format == GL_RGBA || format == GL_BGRA);
	if (zero_on && !gpu_zero && pixels == NULL && target == GL_TEXTURE_2D && level == 0) {
		pixels = zero_pixels(width, height, format, type);      /* lavender: patch_zero.py */
	}
	glTexImage2D(target, level, (GLint)internal_format((GLenum)internal, format), width, height, border, format, type, pixels);
	if (gpu_zero) {
		GLint tex = 0, read = 0, draw = 0;
		GLboolean boxed = glIsEnabled(GL_SCISSOR_TEST), mask[4] = { 1, 1, 1, 1 };
		GLfloat colour[4] = { 0, 0, 0, 0 };

		glGetIntegerv(GL_TEXTURE_BINDING_2D, &tex);
		glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &read);
		glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
		glGetBooleanv(0x0c23, mask);            /* GL_COLOR_WRITEMASK */
		glGetFloatv(0x0c22, colour);            /* GL_COLOR_CLEAR_VALUE */
		if (e->writer == 0) {
			glGenFramebuffers(1, &e->writer);
		}
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, e->writer);
		(glFramebufferTexture2D)(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, (GLuint)tex, 0);
		glDisable(GL_SCISSOR_TEST);
		glColorMask(1, 1, 1, 1);
		glClearColor(0, 0, 0, 0);
		glClear(GL_COLOR_BUFFER_BIT);
		glClearColor(colour[0], colour[1], colour[2], colour[3]);
		glColorMask(mask[0], mask[1], mask[2], mask[3]);
		if (boxed) {
			glEnable(GL_SCISSOR_TEST);
		}
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
		zero_cleared++;
	}''')

sub('''		zero_on = strstr(arguments, "glzero=0") == NULL;        /* lavender: patch_zero.py */''',
    '''		zero_on = strstr(arguments, "glzero=0") == NULL;        /* lavender: patch_zero.py */
		if (strstr(arguments, "glzero=2") != NULL) {
			zero_on = 2;                                    /* lavender: patch_zeroclear.py */
		}''')

open(path, 'w', newline='\n').write(s)
print('ok')
