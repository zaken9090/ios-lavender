r"""lavender: a group's plates under what CoreAnimation draws behind the group's content (eagl.c).

Seen by the user (2026-12-10): in the App Library, when the page is moved up, the tiles "hide behind an
invisible edge" while their icons go on. Screenshots with the finger held (run al1210a): every tile's plate is
cut along one line about a hundred pixels under the search field; above it only the icons are drawn, blurred.

The trace of such a frame (run al1210g, gltrace_function=39): CoreAnimation draws the page into one group -
labels, plates ("vcm"), icons - and, last, a picture of what is behind the page's top (1125 x 426, opaque)
with the blend "behind what is there" (GL_ONE_MINUS_DST_ALPHA, GL_ONE): the backdrop the blur under the search
field needs. Then the group is laid onto the scene, the scene's top is copied, blurred by the mask ("vrb") and
put back. patch_groupside.py keeps the plates beside the group and lays them under the group: in that top part
the group is opaque now, and the plates under it are never seen.

Now, when something is drawn behind the content of a group that has a side, the plates go in first, by the same
draw and the same blend: the picture's colour through the vibrant layer's matrix, times the side's coverage -
so the group holds content over plates over that picture there, as it would with a framebuffer fetch.

Boot-arg glsideunder=0: as before. Log: "groupside: ... drawn behind ..." the first times.

usage: python patch_sideunder.py EAGL_C   (after patch_sidefree.py in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


# our program and its switch (before gside_begin())
sub('''/*
 * group_draw_begin() with no fetch: -1 for a draw that is none of ours''', '''/* lavender (patch_sideunder.py): a group's plates over a picture that is drawn behind the group's content */
static int gside_under_on = 1;          /* boot-arg glsideunder=0 */
static struct eagl *gside_under_e;
static GLuint gside_under;
static GLint gside_under_matrix, gside_under_texmat, gside_under_colours, gside_under_side;
static unsigned gside_undered;
static const char gside_under_fragment[] =
    "#version 300 es@NL@"
    "uniform lowp sampler2D texture0;@NL@"
    "uniform highp vec4 texmat;@NL@"
    "uniform highp sampler2D behind_tex;@NL@"
    "uniform mediump vec4 colours[5];@NL@"
    "in lowp vec4 color;@NL@"
    "in highp vec2 texcoord;@NL@"
    "out highp vec4 result;@NL@"
    "void main() {@NL@"
    "  highp vec4 behind = color * texture(texture0, texcoord * texmat.xy + texmat.zw), s = behind;@NL@"
    "  ivec2 at = clamp(ivec2(gl_FragCoord.xy), ivec2(0), textureSize(behind_tex, 0) - 1);@NL@"
    "  s.rgb = s.rgb / max(s.a, .005);@NL@"
    "  s = clamp(s.r * colours[0] + s.g * colours[1] + s.b * colours[2] + s.a * colours[3] + colours[4], 0., 1.);@NL@"
    "  s.rgb *= s.a;@NL@"
    "  result = behind.a > 0. ? s * texelFetch(behind_tex, at, 0).a : vec4(0.);@NL@"
    "}@NL@";

static bool
gside_under_made(struct eagl *e)
{
	GLint good = 0;

	if (gside_under_e != e) {
		gside_under_e = e;              /* (another context: its own names) */
		gside_under = 0;
	}
	if (gside_under == 0) {
		gside_under = plain_program(gside_under_fragment, "a group's vibrant layer over a picture drawn behind the group's content");
		glGetProgramiv(gside_under, GL_LINK_STATUS, &good);
		if (!good) {
			gside_under_on = 0;
			return false;
		}
		gside_under_matrix = glGetUniformLocation(gside_under, "vertex_matrix");
		gside_under_texmat = glGetUniformLocation(gside_under, "texmat");
		gside_under_colours = glGetUniformLocation(gside_under, "colours");
		gside_under_side = glGetUniformLocation(gside_under, "behind_tex");
	}
	return true;
}

/* Is the blend "behind what is there" (the destination's opacity decides)? */
static bool
gside_blend_behind(void)
{
	GLint from = 0, to = 0;

	if (!glIsEnabled(GL_BLEND)) {
		return false;
	}
	glGetIntegerv(GL_BLEND_SRC_RGB, &from);
	glGetIntegerv(GL_BLEND_DST_RGB, &to);
	return from == 0x0305 && to == 1;       /* GL_ONE_MINUS_DST_ALPHA, GL_ONE */
}

/*
 * group_draw_begin() with no fetch: -1 for a draw that is none of ours'''.replace('@NL@', NL))

# gside_begin(): the new case, before the one of a group with a side laid onto something
sub('''	} else if (e->program != 0 && e->bound[0] != 0 && e->bound[0] != e->colour && (from = group_of(e, e->bound[0])) != NULL &&
	    from->state == GROUP_SIDE && from->side != 0 && !gside_cut()) {
		/* a group with a side drawn onto something: its plates first */
''', '''	} else if (gside_under_on && e->program != 0 && e->bound[0] != 0 && e->bound[0] != e->colour && into != NULL &&
	    into->state == GROUP_SIDE && into->side != 0 && !into->side_laid && gside_blend_behind() &&
	    group_uniform(e, "vertex_matrix", matrix) && gside_under_made(e)) {
		/*
		 * (patch_sideunder.py) a picture drawn behind the content of a group with a side: the plates first, by the same
		 * draw and blend - the picture through the layer's matrix, by the side's coverage
		 */
		if (!group_uniform(e, "texmat0", texmat)) {
			texmat[0] = texmat[1] = 1;
		}
		clear_now(e);
		glActiveTexture(GL_TEXTURE0 + GSIDE_UNIT);
		glGetIntegerv(GL_TEXTURE_BINDING_2D, &gside_unit7);
		(glBindTexture)(GL_TEXTURE_2D, into->side);
		glActiveTexture(GL_TEXTURE0 + e->unit);
		glUseProgram(gside_under);
		glUniformMatrix4fv(gside_under_matrix, 1, 0, matrix);
		glUniform4fv(gside_under_texmat, 1, texmat);
		glUniform4fv(gside_under_colours, 5, into->colours);
		glUniform1i(gside_under_side, GSIDE_UNIT);
		/* (the blend stays as CoreAnimation set it: group_draw_end() puts back what is noted here) */
		e->group_blend = glIsEnabled(GL_BLEND);
		glGetIntegerv(GL_BLEND_SRC_RGB, &e->group_blend_func[0]);
		glGetIntegerv(GL_BLEND_DST_RGB, &e->group_blend_func[1]);
		glGetIntegerv(GL_BLEND_SRC_ALPHA, &e->group_blend_func[2]);
		glGetIntegerv(GL_BLEND_DST_ALPHA, &e->group_blend_func[3]);
		if (gside_undered++ < 4) {
			say("redwood-gl: groupside: frame %u: texture %u drawn behind the content of group %u by program %u (function %u): "
			    "the group's vibrant layers over it first@NL@", e->frames + 1, e->bound[0], e->colour, e->program, function);
		}
		gside_end = 4;
	} else if (e->program != 0 && e->bound[0] != 0 && e->bound[0] != e->colour && (from = group_of(e, e->bound[0])) != NULL &&
	    from->state == GROUP_SIDE && from->side != 0 && !gside_cut()) {
		/* a group with a side drawn onto something: its plates first */
'''.replace('@NL@', NL))

sub('''		gside_on = strstr(arguments, "glgroupside=0") == NULL;          /* lavender: patch_groupside.py */
''', '''		gside_on = strstr(arguments, "glgroupside=0") == NULL;          /* lavender: patch_groupside.py */
		gside_under_on = strstr(arguments, "glsideunder=0") == NULL;    /* lavender: patch_sideunder.py */
''')
open(path, 'w', newline='\n').write(s)
print('ok')
