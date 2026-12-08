"""lavender: CoreAnimation's function 66 ("lub") darkens what is drawn by its colour (eagl.c, gllub).

The screen went dark blue, black and blue again when the phone was woken. The window server ends
every frame with a "lub" draw over the whole screen: no program, no texture, colour 1 1 1 1, blend
off, numbers .05 1 1. Before the display goes off its colour is 0 0 0 1 (run ul2, frame 908): the
fade to black. A colour that multiplies what is there: 1 leaves the frame as it is, 0 makes it
black. eagl left every draw with no program and no texture out, so the last frame before the
display went off stayed bright; on waking backboardd shows that frame again (xnu 1310's log, run
wk2: the lock screen at full brightness first), then its wake animation from dark blue to blue.

No framebuffer fetch is needed: blending (zero, source colour) multiplies what is there by the
draw's colour. Only a "lub" whose colour is not white is drawn (white changes nothing, and a
full-screen pass every frame would cost bandwidth). Boot-arg gllub=0: left out, as before.

usage: python patch_lub.py EAGL_C   (after patch_groupside.py in userland.yml: uses its gside_* draw)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


# the function, the switch, and the test for a colour that is not white
sub('''plain_draw_begin(struct eagl *e, GLint enabled[4])
{''', '''plain_draw_begin(struct eagl *e, GLint enabled[4])
{
	bool lub_draw = false;                  /* lavender: patch_lub.py */''')

sub('''static int gside_on = 1;                /* boot-arg glgroupside=0 */''',
    '''static int gside_on = 1;                /* boot-arg glgroupside=0 */
/*
 * lavender (patch_lub.py): function 66 ("lub") multiplies what is there by its colour - white every
 * frame, black for the fade before the display goes off. Drawn (blend zero, source colour) only when
 * its colour is not white. Boot-arg gllub=0: left out.
 */
#define FUNCTION_LUB    66
#ifndef GL_ZERO
#define GL_ZERO                         0
#endif
#ifndef GL_SRC_COLOR
#define GL_SRC_COLOR                    0x0300
#endif
#ifndef GL_FUNC_ADD
#define GL_FUNC_ADD                     0x8006
#endif
#ifndef GL_BLEND_EQUATION_RGB
#define GL_BLEND_EQUATION_RGB           0x8009
#endif
#ifndef GL_BLEND_EQUATION_ALPHA
#define GL_BLEND_EQUATION_ALPHA         0x883d
#endif
#ifndef GL_CURRENT_VERTEX_ATTRIB
#define GL_CURRENT_VERTEX_ATTRIB        0x8626
#endif
static int lub_on = 1;
static bool lub_blend_saved;
static GLboolean lub_was_on;
static GLint lub_blend[6];
static unsigned lub_told;''')

# lub_dims after the gside draw globals (it reads the draw's vertices the same way)
sub('''static GLsizei gside_count;''', '''static GLsizei gside_count;

/* lavender (patch_lub.py): is the colour of this draw (array or constant) other than white? */
static bool
lub_dims(struct eagl *e)
{
	GLint on = 0;
	GLfloat colour[4] = { 1, 1, 1, 1 };

	glGetVertexAttribiv(1, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &on);
	if (!on) {
		glGetVertexAttribfv(1, GL_CURRENT_VERTEX_ATTRIB, colour);
		return colour[0] < .999f || colour[1] < .999f || colour[2] < .999f;
	}
	if (e->arrays[1].pointer == NULL || (uintptr_t)e->arrays[1].pointer < 0x100000 || gside_count <= 0 ||
	    (e->arrays[1].type != GL_HALF_FLOAT && e->arrays[1].type != GL_FLOAT) ||
	    (gside_indices != NULL && (uintptr_t)gside_indices < 0x100000)) {
		return false;
	}
	for (GLsizei i = 0; i < gside_count && i < 64; i++) {
		unsigned vertex = gside_indices == NULL ? (unsigned)(gside_first + i) : gside_type == GL_UNSIGNED_SHORT ?
		    ((const uint16_t *)gside_indices)[i] : gside_type == GL_UNSIGNED_BYTE ? ((const uint8_t *)gside_indices)[i] :
		    ((const uint32_t *)gside_indices)[i];
		const uint8_t *at = (const uint8_t *)e->arrays[1].pointer + (size_t)vertex * (size_t)e->arrays[1].stride;

		if (e->arrays[1].type == GL_HALF_FLOAT) {
			uint16_t halves[3];

			memcpy(halves, at, sizeof(halves));
			for (unsigned part = 0; part < 3; part++) {
				colour[part] = half_float(halves[part]);
			}
		} else {
			memcpy(colour, at, 3 * sizeof(GLfloat));
		}
		if (colour[0] < .999f || colour[1] < .999f || colour[2] < .999f) {
			return true;
		}
	}
	return false;
}''')

# drawn rather than left out
sub('''	if (!plain_draws || (plain_draws == 1 && e->bound[0] == 0) || reads_what_it_writes(e) ||''',
    '''	lub_draw = lub_on && function == FUNCTION_LUB && e->bound[0] == 0 && plain_draws != 0 && lub_dims(e);
	if ((!lub_draw && (!plain_draws || (plain_draws == 1 && e->bound[0] == 0))) || reads_what_it_writes(e) ||''')

sub('''	e->blended = 0;
	if (e->bound[0] != 0 && plain_draws != 3 && function == FUNCTION_VIBRANT_MATRIX''', '''	e->blended = 0;
	if (lub_draw) {
		/* lavender (patch_lub.py): what is there times the colour */
		lub_was_on = glIsEnabled(GL_BLEND);
		glGetIntegerv(GL_BLEND_SRC_RGB, &lub_blend[0]);
		glGetIntegerv(GL_BLEND_DST_RGB, &lub_blend[1]);
		glGetIntegerv(GL_BLEND_SRC_ALPHA, &lub_blend[2]);
		glGetIntegerv(GL_BLEND_DST_ALPHA, &lub_blend[3]);
		glGetIntegerv(GL_BLEND_EQUATION_RGB, &lub_blend[4]);
		glGetIntegerv(GL_BLEND_EQUATION_ALPHA, &lub_blend[5]);
		glEnable(GL_BLEND);
		glBlendEquation(GL_FUNC_ADD);
		glBlendFuncSeparate(GL_ZERO, GL_SRC_COLOR, GL_ZERO, GL_ONE);
		lub_blend_saved = true;
		if (lub_told++ < 8) {
			say("redwood-gl: \\"lub\\" with a colour other than white: what is there times its colour (gllub=0: left out)\\n");
		}
	}
	if (e->bound[0] != 0 && plain_draws != 3 && function == FUNCTION_VIBRANT_MATRIX''')

sub('''	glUseProgram(0);
	if (e->blended) {
		glEnable(GL_BLEND);
		e->blended = 0;
	}''', '''	glUseProgram(0);
	if (lub_blend_saved) {
		/* lavender (patch_lub.py): CoreAnimation's blending back */
		lub_blend_saved = false;
		glBlendFuncSeparate((GLenum)lub_blend[0], (GLenum)lub_blend[1], (GLenum)lub_blend[2], (GLenum)lub_blend[3]);
		glBlendEquationSeparate((GLenum)lub_blend[4], (GLenum)lub_blend[5]);
		if (!lub_was_on) {
			glDisable(GL_BLEND);
		}
	}
	if (e->blended) {
		glEnable(GL_BLEND);
		e->blended = 0;
	}''')

sub('''		gside_on = strstr(arguments, "glgroupside=0") == NULL;          /* lavender: patch_groupside.py */''',
    '''		gside_on = strstr(arguments, "glgroupside=0") == NULL;          /* lavender: patch_groupside.py */
		lub_on = strstr(arguments, "gllub=0") == NULL;                  /* lavender: patch_lub.py */''')

open(path, 'w', newline='\n').write(s)
print('patch_lub: ok')
