r"""lavender: a group's plates also under the blur whose radius varies (eagl.c).

Seen by the user (2026-12-10): in the App Library, when the page is moved up, the tiles "hide behind an
invisible edge" while their icons go on. Screenshots with the finger held (run al1210a): every tile's plate is
cut along one line about a hundred pixels under the search field; above it only the icons are drawn, blurred.

While the page moves CoreAnimation draws it into one group and lays that group in two parts: the page itself
with "img"/"cim" onto the scene, and the strip under the search field through the blur whose radius varies:
the group is drawn ("img") into a smaller, empty texture, the blur's picture (704 x 256), its levels are made
of that, and "vrb" (function 39, eagl's vblur_draw_begin()) lays them by the mask. patch_groupside.py keeps the
tiles' plates beside the group and puts them under the group at an "img"/"cim" lay, over a copy of what is
behind - in the blur's picture nothing is behind, so the strip got none.

Now (1) a group with a side that is drawn into a texture holding nothing yet takes its side along, into a side
of that texture's (the same draw with a plain program), and (2) a "vrb" draw that reads a picture with such a
side gets the plates first: the same draw with our program over a copy of what is behind (CoreAnimation's
matrix for draws with no program, texture coordinates in pixels), then CoreAnimation's own draw. The plates in the strip are not blurred (the icons are): their edges stay sharp for
those hundred pixels.

Boot-arg glsidevrb=0: as before.

usage: python patch_sidevrb.py EAGL_C   (after patch_sidefree.py in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int gside_on = 1;                /* boot-arg glgroupside=0 */
''', '''static int gside_on = 1;                /* boot-arg glgroupside=0 */
static int gside_vrb_on = 1;            /* boot-arg glsidevrb=0 (patch_sidevrb.py) */
''')
# a program that copies a side as it is, by CoreAnimation's own arrays (before gside_begin())
sub('''/*
 * group_draw_begin() with no fetch: -1 for a draw that is none of ours''', '''/* lavender (patch_sidevrb.py): a side drawn into another side as it is */
#define GSIDE_SMALLER   26              /* CoreAnimation's function that makes the blur's picture of the page (four samples) */
static struct eagl *gside_pass_e;
static GLuint gside_pass;
static GLint gside_pass_matrix, gside_pass_texmat;
static unsigned gside_passed;
static const char gside_pass_fragment[] =
    "#version 300 es''' + NL + '''"
    "uniform lowp sampler2D texture0;''' + NL + '''"
    "uniform highp vec4 texmat;''' + NL + '''"
    "in lowp vec4 color;''' + NL + '''"
    "in highp vec2 texcoord;''' + NL + '''"
    "out lowp vec4 result;''' + NL + '''"
    "void main() {''' + NL + '''"
    "  result = color.a * texture(texture0, texcoord * texmat.xy + texmat.zw);''' + NL + '''"
    "}''' + NL + '''";

static bool
gside_pass_made(struct eagl *e)
{
	GLint good = 0;

	if (gside_pass_e != e) {
		gside_pass_e = e;               /* (another context: its own names) */
		gside_pass = 0;
	}
	if (gside_pass == 0) {
		gside_pass = plain_program(gside_pass_fragment, "a group's side, made smaller with it");
		glGetProgramiv(gside_pass, GL_LINK_STATUS, &good);
		if (!good) {
			gside_vrb_on = 0;
			return false;
		}
		gside_pass_matrix = glGetUniformLocation(gside_pass, "vertex_matrix");
		gside_pass_texmat = glGetUniformLocation(gside_pass, "texmat");
	}
	return true;
}

/*
 * group_draw_begin() with no fetch: -1 for a draw that is none of ours''')
sub('''	if (e->program == 0 && function == FUNCTION_VIBRANT_MATRIX && function_given[function] == 20 && e->bound[0] != 0 &&
	    e->bound[0] != e->colour && into != NULL) {
		/* a vibrant layer drawn into a group: its coverage, beside it, where the group holds nothing */
''', '''	if (into != NULL && e->program != 0 && (function == GSIDE_SMALLER || into->state == GROUP_FRESH)) {
		into->side_laid &= (uint8_t)~2;         /* (patch_sidevrb.py: the blur's picture is made anew; its side below, if any) */
	}
	if (e->program == 0 && function == FUNCTION_VIBRANT_MATRIX && function_given[function] == 20 && e->bound[0] != 0 &&
	    e->bound[0] != e->colour && into != NULL) {
		/* a vibrant layer drawn into a group: its coverage, beside it, where the group holds nothing */
''')
sub('''	} else if (e->program != 0 && e->bound[0] != 0 && e->bound[0] != e->colour && (from = group_of(e, e->bound[0])) != NULL &&
	    from->state == GROUP_SIDE && from->side != 0) {
		/* a group with a side drawn onto something: its plates first */
		if (!(function == 1 || function == 3) || !group_uniform(e, "vertex_matrix", matrix) || !gside_programs(e)) {
''', '''	} else if (gside_vrb_on && e->program != 0 && into != NULL && (function == GSIDE_SMALLER ||
	    ((function == 1 || function == 3) && into->state == GROUP_FRESH)) && e->bound[0] != 0 &&
	    e->bound[0] != e->colour && (from = group_of(e, e->bound[0])) != NULL && from != into && from->state == GROUP_SIDE &&
	    from->side != 0 && group_uniform(e, "vertex_matrix", matrix) && gside_programs(e) && gside_pass_made(e)) {
		/*
		 * (patch_sidevrb.py) a group with a side drawn into another texture that holds nothing yet ("img"/"cim": there is
		 * nothing behind to put its plates over), or made smaller into one - the picture the blur whose radius varies
		 * is made of: its side goes along, into a side of that texture's, by the same draw
		 */
		GLint tw = 0, th = 0, binding = 0;
		GLfloat clear[4];
		bool anew = into->state != GROUP_SIDE || (into->side_laid & 1);

		if (!group_uniform(e, "texmat0", texmat)) {
			texmat[0] = texmat[1] = 1;
		}
		glActiveTexture(GL_TEXTURE0 + GSIDE_UNIT);
		glGetIntegerv(GL_TEXTURE_BINDING_2D, &binding);
		glBindTexture(GL_TEXTURE_2D, e->colour);         /* (CoreAnimation's name: mapped) */
		glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_WIDTH, &tw);
		glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_HEIGHT, &th);
		if (tw > 0 && th > 0 && (into->side == 0 || into->side_w != tw || into->side_h != th)) {
			if (into->side == 0) {
				glGenTextures(1, &into->side);
			}
			(glBindTexture)(GL_TEXTURE_2D, into->side);
			glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, tw, th, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
			glTexParameteri(GL_TEXTURE_2D, 0x2801, 0x2601);
			glTexParameteri(GL_TEXTURE_2D, 0x2800, 0x2601);
			glTexParameteri(GL_TEXTURE_2D, 0x2802, 0x812f);
			glTexParameteri(GL_TEXTURE_2D, 0x2803, 0x812f);
			into->side_w = tw;
			into->side_h = th;
			anew = true;
		}
		(glBindTexture)(GL_TEXTURE_2D, (GLuint)binding);
		glActiveTexture(GL_TEXTURE0 + e->unit);
		if (tw <= 0 || th <= 0 || into->side == 0) {
			return -1;
		}
		clear_now(e);
		glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &gside_read);
		glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &gside_draw);
		glBindFramebuffer(GL_FRAMEBUFFER, gside_fb);
		(glFramebufferTexture2D)(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, into->side, 0);
		if (anew) {
			GLboolean boxed = glIsEnabled(GL_SCISSOR_TEST);

			glGetFloatv(GL_COLOR_CLEAR_VALUE, clear);
			glDisable(GL_SCISSOR_TEST);
			glClearColor(0, 0, 0, 0);
			glClear(GL_COLOR_BUFFER_BIT);
			glClearColor(clear[0], clear[1], clear[2], clear[3]);
			if (boxed) {
				glEnable(GL_SCISSOR_TEST);
			}
		}
		into->side_laid = 2;            /* (the blur's picture: its side is good until it is laid, whatever is cleared or drawn) */
		memcpy(into->colours, from->colours, sizeof(into->colours));
		glActiveTexture(GL_TEXTURE0);
		(glBindTexture)(GL_TEXTURE_2D, from->side);
		glActiveTexture(GL_TEXTURE0 + e->unit);
		glUseProgram(gside_pass);
		glUniformMatrix4fv(gside_pass_matrix, 1, 0, matrix);
		glUniform4fv(gside_pass_texmat, 1, texmat);
		e->group_blend = glIsEnabled(GL_BLEND);
		glGetIntegerv(GL_BLEND_SRC_RGB, &e->group_blend_func[0]);
		glGetIntegerv(GL_BLEND_DST_RGB, &e->group_blend_func[1]);
		glGetIntegerv(GL_BLEND_SRC_ALPHA, &e->group_blend_func[2]);
		glGetIntegerv(GL_BLEND_DST_ALPHA, &e->group_blend_func[3]);
		glDisable(GL_BLEND);
		if (gside_passed++ < 4) {
			say("redwood-gl: groupside: frame %u: group %u drawn into the empty %u (%dx%d) by function %u: its side goes along''' + NL + '''", e->frames + 1,
			    e->bound[0], e->colour, tw, th, function);
		}
		into->state = GROUP_SIDE;
		gside_end = 1 | 2;
	} else if ((e->program != 0 || (gside_vrb_on && function == FUNCTION_VARIABLE_BLUR)) && e->bound[0] != 0 &&
	    e->bound[0] != e->colour && (from = group_of(e, e->bound[0])) != NULL && from->side != 0 &&
	    (from->state == GROUP_SIDE || (e->program == 0 && (from->side_laid & 2)))) {
		/* a group with a side drawn onto something: its plates first */
		/* (patch_sidevrb.py: also when it is the blur whose radius varies that reads it, a draw with no program) */
		bool vrb = e->program == 0;

		if (vrb) {
			memcpy(matrix, e->matrix != NULL ? e->matrix : identity, sizeof(matrix));
		}
		if ((!vrb && (!(function == 1 || function == 3) || !group_uniform(e, "vertex_matrix", matrix))) || !gside_programs(e)) {
''')
sub('''		if (!group_uniform(e, "texmat0", texmat)) {
			texmat[0] = texmat[1] = 1;
		}
		if (!gside_box(e, matrix, &x0, &y0, &x1, &y1)) {
			return -1;              /* (nothing of it is drawn) */
		}
		clear_now(e);
		gside_copy_box(e, x0, y0, x1, y1);
''', '''		if (vrb) {
			/* (a draw with no program gives its texture coordinates in pixels) */
			texmat[0] = 1.f / (GLfloat)(from->side_w > 0 ? from->side_w : 1);
			texmat[1] = 1.f / (GLfloat)(from->side_h > 0 ? from->side_h : 1);
		} else if (!group_uniform(e, "texmat0", texmat)) {
			texmat[0] = texmat[1] = 1;
		}
		if (!gside_box(e, matrix, &x0, &y0, &x1, &y1)) {
			return -1;              /* (nothing of it is drawn) */
		}
		clear_now(e);
		gside_copy_box(e, x0, y0, x1, y1);
''')
sub('''		gside_on = strstr(arguments, "glgroupside=0") == NULL;          /* lavender: patch_groupside.py */
''', '''		gside_on = strstr(arguments, "glgroupside=0") == NULL;          /* lavender: patch_groupside.py */
		gside_vrb_on = strstr(arguments, "glsidevrb=0") == NULL;        /* lavender: patch_sidevrb.py */
''')
open(path, 'w', newline='\n').write(s)
print('ok')
