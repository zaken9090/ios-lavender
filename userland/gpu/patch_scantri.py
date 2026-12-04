"""lavender: a frame is copied to its scanout surface by one triangle over the whole screen (eagl.c, glscantri=0: off).

User report 2026-12-04/05: on side swipes of the home screen a diagonal line flickers. A slow video (2026-12-05,
VID_20261205_002653) shows it: a dotted line from the top left corner to the bottom right one, across the whole
wallpaper, for several frames while the picture moves. It is a seam, not a tear: target_to_surface() copied
the canvas into a scanout surface with glBlitFramebuffer, which Mesa draws as two triangles over the screen;
along their shared diagonal some pixels were not written, and the scanout surface's frame of four frames
before shows through there - unseen while nothing moves, dots while it does.

Now the copy is a draw of ours: one triangle that covers the screen (no edge inside it), a fragment program
that fetches the canvas texel at the same place (upside down if the frame is drawn so), no blending, no
scissor. Everything touched is put back. glscantri=0: glBlitFramebuffer as before.

usage: python patch_scantri.py EAGL_C   (after patch_scandetach.py; run by .github/workflows/userland.yml)\n"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int scan_detach = 1;             /* lavender: boot-arg glscandet=0 - patch_scandetach.py off */''',
    '''static int scan_detach = 1;             /* lavender: boot-arg glscandet=0 - patch_scandetach.py off */
static int scan_tri = 1;                /* lavender: boot-arg glscantri=0 - patch_scantri.py off */
static GLuint scan_tri_program;         /* (0: not made yet; ~0u: could not be made) */
static GLint scan_tri_flip;
static GLuint vblur_program(const char *vertex, const char *fragment, const char *what);''')
sub('''		scan_detach = strstr(arguments, "glscandet=0") == NULL; /* lavender: patch_scandetach.py */''',
    '''		scan_detach = strstr(arguments, "glscandet=0") == NULL; /* lavender: patch_scandetach.py */
		scan_tri = strstr(arguments, "glscantri=0") == NULL;    /* lavender: patch_scantri.py */''')

sub('''static void
target_to_surface(struct eagl *e, struct image *image)
{''', r'''/*
 * lavender (patch_scantri.py): the frame in `image` into the colour attachment of the bound draw framebuffer,
 * one triangle over all of it - false if our program could not be made (then glBlitFramebuffer, as before).
 */
static bool
scan_tri_copy(struct eagl *e, struct image *image)
{
	static const char vertex[] =
	    "#version 300 es\n"
	    "void main() {\n"
	    "  gl_Position = vec4(gl_VertexID == 1 ? 3.0 : -1.0, gl_VertexID == 2 ? 3.0 : -1.0, 0.0, 1.0);\n"
	    "}\n";
	static const char fragment[] =
	    "#version 300 es\n"
	    "uniform highp sampler2D source;\n"
	    "uniform highp int flip;\n"
	    "out highp vec4 result;\n"
	    "void main() {\n"
	    "  highp ivec2 at = ivec2(gl_FragCoord.xy);\n"
	    "  if (flip > 0) at.y = flip - 1 - at.y;\n"
	    "  result = texelFetch(source, at, 0);\n"
	    "}\n";
	GLint program = 0, unit = 0, bound = 0, view[4] = { 0, 0, 0, 0 }, mask[4] = { 1, 1, 1, 1 };
	GLboolean scissored, blended, depth, stencil, cull, dither;

	(void)e;
	if (scan_tri_program == ~0u) {
		return false;
	}
	if (scan_tri_program == 0) {
		GLint good = 0;
		GLuint p = vblur_program(vertex, fragment, "a frame to its scanout surface, one triangle");

		glGetProgramiv(p, GL_LINK_STATUS, &good);
		if (!good) {
			scan_tri_program = ~0u;
			return false;
		}
		glGetIntegerv(0x8b8d, &program);                /* GL_CURRENT_PROGRAM */
		glUseProgram(p);
		glUniform1i(glGetUniformLocation(p, "source"), 7);
		scan_tri_flip = glGetUniformLocation(p, "flip");
		glUseProgram((GLuint)program);
		scan_tri_program = p;
	}
	glGetIntegerv(0x8b8d, &program);                        /* GL_CURRENT_PROGRAM */
	glGetIntegerv(0x84e0, &unit);                           /* GL_ACTIVE_TEXTURE */
	glGetIntegerv(0x0ba2, view);                            /* GL_VIEWPORT */
	glGetIntegerv(0x0c23, mask);                            /* GL_COLOR_WRITEMASK */
	scissored = glIsEnabled(GL_SCISSOR_TEST);
	blended = glIsEnabled(0x0be2);                          /* GL_BLEND */
	depth = glIsEnabled(0x0b71);                            /* GL_DEPTH_TEST */
	stencil = glIsEnabled(0x0b90);                          /* GL_STENCIL_TEST */
	cull = glIsEnabled(0x0b44);                             /* GL_CULL_FACE */
	dither = glIsEnabled(0x0bd0);                           /* GL_DITHER */
	glActiveTexture(0x84c0 + 7);                    /* GL_TEXTURE0 */
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
	glBindTexture(GL_TEXTURE_2D, image->texture);
	glDisable(GL_SCISSOR_TEST);
	glDisable(0x0be2);
	glDisable(0x0b71);
	glDisable(0x0b90);
	glDisable(0x0b44);
	glDisable(0x0bd0);
	glColorMask(1, 1, 1, 1);
	glViewport(0, 0, image->width, image->height);
	glUseProgram(scan_tri_program);
	glUniform1i(scan_tri_flip, image->invert ? image->height : 0);
	glDrawArrays(GL_TRIANGLES, 0, 3);
	/* back as it was */
	glUseProgram((GLuint)program);
	glViewport(view[0], view[1], view[2], view[3]);
	glColorMask((GLboolean)mask[0], (GLboolean)mask[1], (GLboolean)mask[2], (GLboolean)mask[3]);
	(dither ? glEnable : glDisable)(0x0bd0);
	(cull ? glEnable : glDisable)(0x0b44);
	(stencil ? glEnable : glDisable)(0x0b90);
	(depth ? glEnable : glDisable)(0x0b71);
	(blended ? glEnable : glDisable)(0x0be2);
	(scissored ? glEnable : glDisable)(GL_SCISSOR_TEST);
	glBindTexture(GL_TEXTURE_2D, (GLuint)bound);
	glActiveTexture((GLenum)unit);
	return true;
}

static void
target_to_surface(struct eagl *e, struct image *image)
{''')

sub('''			glDisable(GL_SCISSOR_TEST);
			glBlitFramebuffer(0, 0, image->width, image->height, 0, image->invert ? image->height : 0, image->width,
			    image->invert ? 0 : image->height, GL_COLOR_BUFFER_BIT, GL_NEAREST);
			if (boxed) {''', '''			glDisable(GL_SCISSOR_TEST);
			if (!(scan_tri && scan_tri_copy(e, image))) {   /* lavender: patch_scantri.py */
				glBlitFramebuffer(0, 0, image->width, image->height, 0, image->invert ? image->height : 0, image->width,
				    image->invert ? 0 : image->height, GL_COLOR_BUFFER_BIT, GL_NEAREST);
			}
			if (boxed) {''')
open(path, 'w', newline='\n').write(s)
print('ok')
