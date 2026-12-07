"""lavender: a vibrant layer inside a group with no framebuffer fetch: its coverage kept beside the group (eagl.c, glgroupside).

The App Library's group tiles vanished (their plates; the icons stayed) while the page moved - a light swipe up
or down, the swipe back from an app. Run sc1 (gltrace_pixel in a tile): in those frames the display got the
page's background and no "vcm" draw at all. While a layer moves or fades CoreAnimation draws it and what is in
it into a picture of its own, a group (here one per tile, 465 x 466), and lays that over the screen; the
tile's plate is a vcm layer (a colour matrix over what is behind), and in the group what is behind it is
the group's picture, cleared to nothing: the matrix over nothing is nothing.

eagl has an answer for that (group_draw_begin(), "A vibrant layer inside a group": the draw keeps its
coverage in the group, and the matrix is put over what is behind when the group is laid on the screen) -
but only with EXT_shader_framebuffer_fetch, which the a5xx does not have (every run has glfetch=0), so
the plates went through patch_vibrantcopy.py's copy of what is behind: of the empty group.

Here, with no fetch, the same is done beside the group:
  - a vcm draw into a group that holds nothing yet (cleared) draws its coverage (the layer's opacity
    times its mask, group_cover_fragment) into a texture of ours of the group's size, "the side", and
    keeps the matrix; what else is drawn into the group (the icons) goes into the group as before;
  - when CoreAnimation lays that group over a picture (its functions "img"/"cim"), the plate is drawn
    first with the same draw: the matrix over a copy of what is behind (the box of the draw's corners
    through CoreAnimation's matrix, within its viewport and scissor), by the side's coverage times the
    draw's colour (the group's opacity) - then the group itself, as CoreAnimation draws it.
That is what the screen gets when the tile is drawn straight onto it (no group). Cost: one copy of the
tile's box and one more draw per laid tile while the page moves.
Not handled (as before: without the plate): a group with a plate read any other way than laid, a vcm drawn
into a group that already holds something, a group laid into another group that holds nothing yet.

Boot-arg glgroupside=0: as before. Log: "groupside: ..." the first times a plate is kept beside a group,
laid, or missed.

usage: python patch_groupside.py EAGL_C   (after patch_vcmover.py in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''enum { GROUP_NONE, GROUP_FRESH, GROUP_VIBRANT };''',
    '''enum { GROUP_NONE, GROUP_FRESH, GROUP_VIBRANT, GROUP_SIDE };    /* (GROUP_SIDE: patch_groupside.py) */''')
sub('''	GLfloat colours[20];            /* ... and that layer's colour matrix */''',
    '''	GLfloat colours[20];            /* ... and that layer's colour matrix */
	GLuint side;                    /* lavender (patch_groupside.py): GROUP_SIDE - the layer's coverage, a texture of ours */
	GLint side_w, side_h;''')

# memo: a group with a plate beside it is not replayed (its lay is two draws)
sub('''	    e->groups[b0].state == GROUP_VIBRANT) {
		return false;''', '''	    e->groups[b0].state >= GROUP_VIBRANT) {      /* (lavender: and GROUP_SIDE, patch_groupside.py) */
		return false;''')

# what is drawn into a group with a plate beside it keeps it there
sub('''		if (into != NULL) {
			if (into->state == GROUP_VIBRANT) {
				group_flatten(e, e->colour, into);
			}
			into->state = GROUP_NONE;
		}
		return 0;''', '''		if (into != NULL) {
			if (into->state == GROUP_VIBRANT) {
				group_flatten(e, e->colour, into);
			}
			into->state = into->state == GROUP_SIDE ? GROUP_SIDE : GROUP_NONE;    /* (lavender: patch_groupside.py) */
		}
		return 0;''')

# group_draw_begin(): with no fetch, ours first
sub('''	bool cover;

	if (!group_vibrant_on || e->colour == 0 || e->framebuffer == 0) {
		return 0;
	}''', '''	bool cover;

	if (gside_on && !fetch_offered) {
		gside_why(e, function, into);   /* lavender: patch_groupside.py (diagnostic) */
	}
	if (!group_vibrant_on || e->colour == 0 || e->framebuffer == 0) {
		return 0;
	}
	if (gside_on && !fetch_offered) {
		int side = gside_begin(e, function, into, enabled);      /* lavender: patch_groupside.py */

		if (side >= 0) {
			return side;
		}
	}''')

# group_draw_end(): what we bound put back
sub('''static void
group_draw_end(struct eagl *e, const GLint enabled[4])
{''', '''static void
group_draw_end(struct eagl *e, const GLint enabled[4])
{
	if (gside_end == 1) {
		/* lavender (patch_groupside.py): CoreAnimation's framebuffer again */
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)gside_read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)gside_draw);
	} else if (gside_end == 2) {
		/* lavender (patch_groupside.py): the group on unit 0 again, unit 7 as it was */
		glActiveTexture(GL_TEXTURE0);
		glBindTexture(GL_TEXTURE_2D, e->bound[0]);
		glActiveTexture(GL_TEXTURE0 + GSIDE_UNIT);
		(glBindTexture)(GL_TEXTURE_2D, (GLuint)gside_unit7);
		glActiveTexture(GL_TEXTURE0 + e->unit);
	}
	gside_end = 0;''')

GSIDE = r'''/*
 * lavender (patch_groupside.py): a vibrant layer inside a group with no framebuffer fetch - its coverage kept
 * beside the group, and put over a copy of what is behind when the group is laid (see the patch's notes).
 */
#define GSIDE_UNIT      7
static int gside_on = 1;                /* boot-arg glgroupside=0 */
static struct eagl *gside_e;
static GLuint gside_cover, gside_over, gside_fb, gside_copy;
static GLint gside_cover_matrix, gside_cover_texmat, gside_over_matrix, gside_over_texmat, gside_over_colours, gside_over_behind,
    gside_over_origin, gside_copy_w, gside_copy_h;
static bool gside_failed;
static int gside_end;                   /* what group_draw_end() puts back: 1 the framebuffers, 2 units 0 and 7 */
static GLint gside_read, gside_draw, gside_unit7;
static int gside_grouped;               /* group_draw_begin()'s answer for the draw at hand */
static const void *gside_indices;       /* ... and the draw (set by the draw functions) */
static GLenum gside_type;
static GLint gside_first;
static GLsizei gside_count;
static unsigned gside_kept, gside_laid, gside_missed;
static char gside_over_fragment[] =     /* (writable: glvcmover=0, patch_vcmover.py) */
    "#version 300 es\n"
    "uniform lowp sampler2D texture0;\n"
    "uniform highp vec4 texmat;\n"
    "uniform highp sampler2D behind_tex;\n"
    "uniform highp vec2 behind_origin;\n"
    "uniform mediump vec4 colours[5];\n"
    "in lowp vec4 color;\n"
    "in highp vec2 texcoord;\n"
    "out highp vec4 result;\n"
    "void main() {\n"
    "  mediump vec4 layer = color * texture(texture0, texcoord * texmat.xy + texmat.zw);\n"
    "  ivec2 at = clamp(ivec2(gl_FragCoord.xy - behind_origin), ivec2(0), textureSize(behind_tex, 0) - 1);\n"
    "  highp vec4 behind = texelFetch(behind_tex, at, 0), s = behind;\n"
    "  s.rgb = s.rgb / max(s.a, .005);\n"
    "  s = clamp(s.r * colours[0] + s.g * colours[1] + s.b * colours[2] + s.a * colours[3] + colours[4], 0., 1.);\n"
    "  s.rgb *= s.a;\n"
    "  result = mix(behind, behind.a > 0. ? s + behind * (1. - s.a) : vec4(0.), layer.a);\n"
    "}\n";

/* Our programs and framebuffer (per context), made the first time; false if they could not be. */
static bool
gside_programs(struct eagl *e)
{
	GLint good = 0, good2 = 0;

	if (gside_e != e) {
		gside_e = e;                    /* (another context: its own names) */
		gside_cover = gside_over = gside_fb = gside_copy = 0;
		gside_copy_w = gside_copy_h = 0;
		gside_failed = false;
	}
	if (gside_failed || gside_cover != 0) {
		return !gside_failed;
	}
	gside_cover = plain_program(group_cover_fragment, "a vibrant layer's coverage, beside its group");
	gside_over = plain_program(gside_over_fragment, "a group's vibrant layer over a copy of what is behind it");
	glGetProgramiv(gside_cover, GL_LINK_STATUS, &good);
	glGetProgramiv(gside_over, GL_LINK_STATUS, &good2);
	if (!good || !good2) {
		gside_failed = true;
		say("redwood-gl: groupside: our programs did not link: vibrant layers in groups as before@NL@");
		return false;
	}
	gside_cover_matrix = glGetUniformLocation(gside_cover, "vertex_matrix");
	gside_cover_texmat = glGetUniformLocation(gside_cover, "texmat");
	gside_over_matrix = glGetUniformLocation(gside_over, "vertex_matrix");
	gside_over_texmat = glGetUniformLocation(gside_over, "texmat");
	gside_over_colours = glGetUniformLocation(gside_over, "colours");
	gside_over_behind = glGetUniformLocation(gside_over, "behind_tex");
	gside_over_origin = glGetUniformLocation(gside_over, "behind_origin");
	glGenFramebuffers(1, &gside_fb);
	return true;
}

/* The box of the draw at hand's corners on the target (through matrix and viewport), narrowing x0..y1 to it. */
static void
gside_bounds(struct eagl *e, const GLfloat *m, const GLint view[4], int *x0, int *y0, int *x1, int *y1)
{
	float low[2] = { 1e9f, 1e9f }, high[2] = { -1e9f, -1e9f };
	size_t stride;
	GLint size = e->arrays[0].size;

	if (e->arrays[0].pointer == NULL || (uintptr_t)e->arrays[0].pointer < 0x100000 || e->arrays[0].type != GL_FLOAT || size < 2 ||
	    gside_count <= 0 || gside_count > 4096 || (gside_indices != NULL && (uintptr_t)gside_indices < 0x100000)) {
		return;                         /* (not arrays of ours to read: the whole box) */
	}
	stride = e->arrays[0].stride != 0 ? (size_t)e->arrays[0].stride : (size_t)size * sizeof(GLfloat);
	for (GLsizei i = 0; i < gside_count; i++) {
		unsigned vertex = gside_indices == NULL ? (unsigned)(gside_first + i) : gside_type == GL_UNSIGNED_SHORT ?
		    ((const uint16_t *)gside_indices)[i] : gside_type == GL_UNSIGNED_BYTE ? ((const uint8_t *)gside_indices)[i] :
		    ((const uint32_t *)gside_indices)[i];
		GLfloat p[4] = { 0, 0, 0, 1 };
		float x, y, w;

		memcpy(p, (const uint8_t *)e->arrays[0].pointer + (size_t)vertex * stride, (size_t)(size > 4 ? 4 : size) * sizeof(GLfloat));
		x = m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12] * p[3];
		y = m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13] * p[3];
		w = m[3] * p[0] + m[7] * p[1] + m[11] * p[2] + m[15] * p[3];
		if (w < 1e-6f) {
			return;                 /* (a corner behind the eye: the whole box) */
		}
		x = (float)view[0] + (x / w + 1.f) * .5f * (float)view[2];
		y = (float)view[1] + (y / w + 1.f) * .5f * (float)view[3];
		low[0] = x < low[0] ? x : low[0];
		low[1] = y < low[1] ? y : low[1];
		high[0] = x > high[0] ? x : high[0];
		high[1] = y > high[1] ? y : high[1];
	}
	if (low[0] > high[0] || low[0] < -1e6f || high[0] > 1e6f || low[1] < -1e6f || high[1] > 1e6f) {
		return;
	}
	*x0 = (int)low[0] - 2 > *x0 ? (int)low[0] - 2 : *x0;
	*y0 = (int)low[1] - 2 > *y0 ? (int)low[1] - 2 : *y0;
	*x1 = (int)high[0] + 3 < *x1 ? (int)high[0] + 3 : *x1;
	*y1 = (int)high[1] + 3 < *y1 ? (int)high[1] + 3 : *y1;
}

/* (diagnostic) a vcm draw into something smaller than the display: what eagl knows of it */
static void
gside_why(struct eagl *e, unsigned function, struct group_texture *into)
{
	GLint view[4] = { 0, 0, 0, 0 };
	static unsigned why_said;


	if (e->program == 0 && function == FUNCTION_VIBRANT_MATRIX && why_said < 16) {
		glGetIntegerv(GL_VIEWPORT, view);
		if (view[2] < 1000 || view[3] < 2000) {
			why_said++;
			say("redwood-gl: groupside: frame %u draw %u: vcm into %u (framebuffer %u, viewport %dx%d): %s, state %d, given %u, "
			    "layer %u@NL@", e->frames + 1, e->draws, e->colour, e->framebuffer, view[2], view[3], into != NULL ? "a group" :
			    image_of(e, e->colour) != NULL ? "a picture of a surface" : "not a group", into != NULL ? into->state : -1,
			    function_given[function], e->bound[0]);
		}
	}
}

/*
 * group_draw_begin() with no fetch: -1 for a draw that is none of ours (the rest of group_draw_begin() then),
 * 1 for the coverage of a vcm draw into a group (drawn into the side, group_draw_end() after), 2 for a group with
 * a plate beside it laid over a picture (the plate drawn now with our program, group_draw_end(), then the draw
 * as CoreAnimation makes it).
 */
static int
gside_begin(struct eagl *e, unsigned function, struct group_texture *into, GLint enabled[4])
{
	static const GLfloat identity[16] = { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1 };
	struct group_texture *from = NULL;
	GLfloat matrix[16], texmat[4] = { 1, 1, 0, 0 };
	GLint view[4] = { 0, 0, 0, 0 }, box[4] = { 0, 0, 0, 0 };
	GLboolean boxed;
	if (e->program == 0 && function == FUNCTION_VIBRANT_MATRIX && function_given[function] == 20 && e->bound[0] != 0 &&
	    e->bound[0] != e->colour && into != NULL && (into->state == GROUP_FRESH || (into->state == GROUP_SIDE &&
	    memcmp(into->colours, function_values[function], sizeof(into->colours)) == 0))) {
		/* a vibrant layer drawn into a group: its coverage, beside it */
		GLint width = 1, height = 1, tw = 0, th = 0, binding = 0;
		GLfloat clear[4] = { 0, 0, 0, 0 };

		if (!gside_programs(e)) {
			return -1;
		}
		glActiveTexture(GL_TEXTURE0);
		glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_WIDTH, &width);
		glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_HEIGHT, &height);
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
			glTexParameteri(GL_TEXTURE_2D, 0x2801, 0x2601);        /* min, mag filter linear (a group may be laid scaled); clamp to edge */
			glTexParameteri(GL_TEXTURE_2D, 0x2800, 0x2601);
			glTexParameteri(GL_TEXTURE_2D, 0x2802, 0x812f);
			glTexParameteri(GL_TEXTURE_2D, 0x2803, 0x812f);
			into->side_w = tw;
			into->side_h = th;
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
		if (into->state == GROUP_FRESH) {
			boxed = glIsEnabled(GL_SCISSOR_TEST);
			glGetFloatv(GL_COLOR_CLEAR_VALUE, clear);
			glDisable(GL_SCISSOR_TEST);
			glClearColor(0, 0, 0, 0);
			glClear(GL_COLOR_BUFFER_BIT);
			glClearColor(clear[0], clear[1], clear[2], clear[3]);
			if (boxed) {
				glEnable(GL_SCISSOR_TEST);
			}
			memcpy(into->colours, function_values[function], sizeof(into->colours));
		}
		texmat[0] = 1.f / (GLfloat)(width > 0 ? width : 1);
		texmat[1] = 1.f / (GLfloat)(height > 0 ? height : 1);
		glUseProgram(gside_cover);
		glUniformMatrix4fv(gside_cover_matrix, 1, 0, e->matrix != NULL ? e->matrix : identity);
		glUniform4fv(gside_cover_texmat, 1, texmat);
		e->group_blend = glIsEnabled(GL_BLEND);
		glGetIntegerv(GL_BLEND_SRC_RGB, &e->group_blend_func[0]);
		glGetIntegerv(GL_BLEND_DST_RGB, &e->group_blend_func[1]);
		glGetIntegerv(GL_BLEND_SRC_ALPHA, &e->group_blend_func[2]);
		glGetIntegerv(GL_BLEND_DST_ALPHA, &e->group_blend_func[3]);
		glEnable(GL_BLEND);
		glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
		if (gside_kept++ < 4) {
			say("redwood-gl: groupside: frame %u: a vibrant layer drawn into group %u (%dx%d): its coverage kept beside it@NL@",
			    e->frames + 1, e->colour, tw, th);
		}
		into->state = GROUP_SIDE;
		gside_end = 1;
	} else if (e->program != 0 && e->bound[0] != 0 && e->bound[0] != e->colour && (from = group_of(e, e->bound[0])) != NULL &&
	    from->state == GROUP_SIDE && from->side != 0) {
		/* a group with a plate beside it, laid over something: the plate first */
		GLint read = 0, draw = 0;
		int x0, y0, x1, y1;

		if (!(function == 1 || function == 3) || !group_uniform(e, "vertex_matrix", matrix) || !gside_programs(e)) {
			if (gside_missed++ < 4) {
				say("redwood-gl: groupside: frame %u: group %u, with a vibrant layer beside it, read by function %u: without "
				    "that layer@NL@", e->frames + 1, e->bound[0], function);
			}
			return -1;
		}
		if (!group_uniform(e, "texmat0", texmat)) {
			texmat[0] = texmat[1] = 1;
		}
		glGetIntegerv(GL_VIEWPORT, view);
		x0 = view[0] > 0 ? view[0] : 0;
		y0 = view[1] > 0 ? view[1] : 0;
		x1 = view[0] + view[2];
		y1 = view[1] + view[3];
		boxed = glIsEnabled(GL_SCISSOR_TEST);
		if (boxed) {
			glGetIntegerv(GL_SCISSOR_BOX, box);
			x0 = box[0] > x0 ? box[0] : x0;
			y0 = box[1] > y0 ? box[1] : y0;
			x1 = box[0] + box[2] < x1 ? box[0] + box[2] : x1;
			y1 = box[1] + box[3] < y1 ? box[1] + box[3] : y1;
		}
		gside_bounds(e, matrix, view, &x0, &y0, &x1, &y1);
		if (x1 <= x0 || y1 <= y0) {
			return -1;              /* (nothing of it is drawn) */
		}
		clear_now(e);
		/* the copy of what is behind, on unit 7 */
		glActiveTexture(GL_TEXTURE0 + GSIDE_UNIT);
		glGetIntegerv(GL_TEXTURE_BINDING_2D, &gside_unit7);
		if (gside_copy == 0 || x1 - x0 > gside_copy_w || y1 - y0 > gside_copy_h) {
			GLsizei w = x1 - x0 > gside_copy_w ? (GLsizei)((x1 - x0 + 63) & ~63) : gside_copy_w;
			GLsizei h = y1 - y0 > gside_copy_h ? (GLsizei)((y1 - y0 + 63) & ~63) : gside_copy_h;

			if (gside_copy == 0) {
				glGenTextures(1, &gside_copy);
			}
			(glBindTexture)(GL_TEXTURE_2D, gside_copy);
			glTexImage2D(GL_TEXTURE_2D, 0, GL_BGRA, w, h, 0, GL_BGRA, GL_UNSIGNED_BYTE, NULL);
			glTexParameteri(GL_TEXTURE_2D, 0x2801, GL_NEAREST);
			glTexParameteri(GL_TEXTURE_2D, 0x2800, GL_NEAREST);
			glTexParameteri(GL_TEXTURE_2D, 0x2802, 0x812f);
			glTexParameteri(GL_TEXTURE_2D, 0x2803, 0x812f);
			gside_copy_w = w;
			gside_copy_h = h;
		} else {
			(glBindTexture)(GL_TEXTURE_2D, gside_copy);
		}
		/* the side on unit 0, for this draw */
		glActiveTexture(GL_TEXTURE0);
		(glBindTexture)(GL_TEXTURE_2D, from->side);
		glActiveTexture(GL_TEXTURE0 + e->unit);
		glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &read);
		glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)draw);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, gside_fb);
		(glFramebufferTexture2D)(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, gside_copy, 0);
		if (boxed) {
			glDisable(GL_SCISSOR_TEST);
		}
		glBlitFramebuffer(x0, y0, x1, y1, 0, 0, x1 - x0, y1 - y0, GL_COLOR_BUFFER_BIT, GL_NEAREST);
		if (boxed) {
			glEnable(GL_SCISSOR_TEST);
		}
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
		glUseProgram(gside_over);
		glUniformMatrix4fv(gside_over_matrix, 1, 0, matrix);
		glUniform4fv(gside_over_texmat, 1, texmat);
		glUniform4fv(gside_over_colours, 5, from->colours);
		glUniform1i(gside_over_behind, GSIDE_UNIT);
		glUniform2f(gside_over_origin, (GLfloat)x0, (GLfloat)y0);
		e->group_blend = glIsEnabled(GL_BLEND);
		glGetIntegerv(GL_BLEND_SRC_RGB, &e->group_blend_func[0]);
		glGetIntegerv(GL_BLEND_DST_RGB, &e->group_blend_func[1]);
		glGetIntegerv(GL_BLEND_SRC_ALPHA, &e->group_blend_func[2]);
		glGetIntegerv(GL_BLEND_DST_ALPHA, &e->group_blend_func[3]);
		glDisable(GL_BLEND);            /* (the program blends) */
		if (gside_laid++ < 4) {
			say("redwood-gl: groupside: frame %u: group %u laid into %u, its vibrant layer first over a copy of %d,%d %dx%d@NL@",
			    e->frames + 1, e->bound[0], e->colour, x0, y0, x1 - x0, y1 - y0);
		}
		if (into != NULL && into->state != GROUP_SIDE) {
			into->state = GROUP_NONE;       /* (something is drawn into it now) */
		}
		gside_end = 2;
	} else {
		return -1;
	}
	for (GLuint i = 0; i < 3; i++) {
		glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &enabled[i]);
		if (!enabled[i]) {
			glEnableVertexAttribArray(i);
		}
	}
	return gside_end;
}

'''.replace('@NL@', NL)

sub('''/*
 * Before a draw: is it one of the above, and if so, set up for it''', GSIDE + '''/*
 * Before a draw: is it one of the above, and if so, set up for it''')

# the draw functions: the draw at hand for gside_bounds(), and a second draw after ours
sub('''	} else if (group_draw_begin(e, enabled)) {
		glDrawArrays(mode, first, count);
		group_draw_end(e, enabled);
	} else {
		plain = plain_draw_begin(e, enabled);''', '''	} else if ((gside_first = first, gside_count = count, gside_indices = NULL, gside_type = 0,
	    gside_grouped = group_draw_begin(e, enabled)) == 1) {
		glDrawArrays(mode, first, count);
		group_draw_end(e, enabled);
	} else {
		if (gside_grouped == 2) {
			glDrawArrays(mode, first, count);       /* lavender (patch_groupside.py): the group's vibrant layer, then the group */
			group_draw_end(e, enabled);
		}
		plain = plain_draw_begin(e, enabled);''')
sub('''	} else if (group_draw_begin(e, enabled)) {
		glDrawElements(mode, count, type, indices);
		group_draw_end(e, enabled);
	} else {
		plain = plain_draw_begin(e, enabled);''', '''	} else if ((gside_first = 0, gside_count = count, gside_indices = indices, gside_type = type,
	    gside_grouped = group_draw_begin(e, enabled)) == 1) {
		glDrawElements(mode, count, type, indices);
		group_draw_end(e, enabled);
	} else {
		if (gside_grouped == 2) {
			glDrawElements(mode, count, type, indices);     /* lavender (patch_groupside.py): the group's vibrant layer, then the group */
			group_draw_end(e, enabled);
		}
		plain = plain_draw_begin(e, enabled);''')

# the boot-arg
sub('''		group_vibrant_on = strstr(arguments, "glgroup=0") == NULL;''', '''		group_vibrant_on = strstr(arguments, "glgroup=0") == NULL;
		gside_on = strstr(arguments, "glgroupside=0") == NULL;          /* lavender: patch_groupside.py */
		if (strstr(arguments, "glvcmover=0") != NULL) {
			char *over = strstr(gside_over_fragment, " + behind * (1. - s.a)");

			if (over != NULL) {
				memset(over, ' ', strlen(" + behind * (1. - s.a)"));
			}
		}''')

open(path, 'w', newline='\n').write(s)
print('ok')
