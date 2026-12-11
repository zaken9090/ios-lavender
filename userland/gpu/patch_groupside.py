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

Run sc4 (gltrace_place on a tile) showed where: while the page moves, CoreAnimation draws the whole page -
plates and icons - into one group (1125 x 2128) and lays that over the background with a blur whose radius
varies (the feather under the search field). The plates' vcm draws go into that group, over its nothing.

Here, with no fetch, the same is done beside the group:
  - a vcm draw into a group also draws its coverage (the layer's opacity times its mask) into a texture of
    ours of the group's size, "the side" - only where the group holds nothing (a copy of the group's box
    says where; where it holds something the draw is made there, as before) - and keeps the matrix;
    what else is drawn into the group (the icons) goes into the group as before;
  - when CoreAnimation lays that group onto something (functions "img"/"cim", reading it on unit 0), the
    plates are drawn first with the same draw: the matrix over a copy of what is behind (the box of the
    draw's corners through CoreAnimation's matrix, within its viewport and scissor), by the side's
    coverage times the draw's colour (the group's opacity) - then the group, as CoreAnimation draws it.
  - the side starts anew with the first vcm draw into the group after it was cleared or laid.
That is what the screen gets when the page is drawn straight onto it. Cost while the page moves: a copy of
each plate's box, and a copy of the laid group's box with one more draw. The plates are not blurred with
the page under the search field's feather (the icons are).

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
	GLint side_w, side_h;
	uint8_t side_laid;              /* ... drawn onto something since its coverage was started (the next vcm draw starts it anew) */
	uint8_t side_more;              /* ... vibrant layers of other matrices: gside_more[side_more - 1] (0: none) */''')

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
			into->state = into->state == GROUP_SIDE && !into->side_laid ? GROUP_SIDE : GROUP_NONE;     /* (lavender: patch_groupside.py) */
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
	if (gside_end & 8) {
		gside_more_lay(e);              /* lavender (patch_groupside.py): the group's vibrant layers of other matrices */
	}
	if (gside_end & 1) {
		/* lavender (patch_groupside.py): CoreAnimation's framebuffer again */
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)gside_read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)gside_draw);
	}
	if (gside_end & 2) {
		/* lavender (patch_groupside.py): the group on unit 0 again */
		glActiveTexture(GL_TEXTURE0);
		glBindTexture(GL_TEXTURE_2D, e->bound[0]);
		glActiveTexture(GL_TEXTURE0 + e->unit);
	}
	if (gside_end & 4) {
		/* lavender (patch_groupside.py): unit 7 as it was */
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
static GLint gside_cover_matrix, gside_cover_texmat, gside_cover_behind, gside_cover_origin, gside_over_matrix, gside_over_texmat, gside_over_colours, gside_over_behind,
    gside_over_origin, gside_copy_w, gside_copy_h;
static bool gside_failed;
static int gside_end;                   /* what group_draw_end() puts back: 1 the framebuffers, 2 unit 0, 4 unit 7 */
static GLint gside_read, gside_draw, gside_unit7;
static int gside_grouped;               /* group_draw_begin()'s answer for the draw at hand */
static const void *gside_indices;       /* ... and the draw (set by the draw functions) */
static GLenum gside_type;
static GLint gside_first;
static GLsizei gside_count;
static GLenum gside_mode;
static unsigned gside_kept, gside_laid, gside_missed;
/*
 * A group can get vibrant layers of more than one matrix (the expanded flashlight slider: its separators and its
 * fill): the first is the group's own side, the others are kept here, by group, each with its own coverage.
 */
#define GSIDE_MORE      16
#define GSIDE_LAYERS    3
static struct gside_more {
	GLuint group;                   /* (CoreAnimation's texture name; 0: free) */
	int n;
	GLuint side[GSIDE_LAYERS];
	GLint w, h;
	GLfloat colours[GSIDE_LAYERS][20];
} gside_more[GSIDE_MORE];
static unsigned gside_more_next;
static struct gside_more *gside_more_at;        /* the lay at hand (group_draw_end() draws its layers) */
static int gside_more_box[4];
static const char gside_cover_fragment[] =
    "#version 300 es\n"
    "uniform lowp sampler2D texture0;\n"
    "uniform highp vec4 texmat;\n"
    "uniform highp sampler2D behind_tex;\n"
    "uniform highp vec2 behind_origin;\n"
    "in lowp vec4 color;\n"
    "in highp vec2 texcoord;\n"
    "out lowp vec4 result;\n"
    "void main() {\n"
    "  ivec2 at = clamp(ivec2(gl_FragCoord.xy - behind_origin), ivec2(0), textureSize(behind_tex, 0) - 1);\n"
    "  result = texelFetch(behind_tex, at, 0).a > 0. ? vec4(0.) : color * texture(texture0, texcoord * texmat.xy + texmat.zw);\n"
    "}\n";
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
	gside_cover = plain_program(gside_cover_fragment, "a vibrant layer's coverage, beside its group, where the group holds nothing");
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
	gside_cover_behind = glGetUniformLocation(gside_cover, "behind_tex");
	gside_cover_origin = glGetUniformLocation(gside_cover, "behind_origin");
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

/* (diagnostic) the first vcm draws into groups: what eagl knows of them */
static void
gside_why(struct eagl *e, unsigned function, struct group_texture *into)
{
	GLint view[4] = { 0, 0, 0, 0 };
	static unsigned why_said;

	if (e->program == 0 && function == FUNCTION_VIBRANT_MATRIX && into != NULL && why_said < 8) {
		why_said++;
		glGetIntegerv(GL_VIEWPORT, view);
		say("redwood-gl: groupside: frame %u draw %u: vcm into group %u (framebuffer %u, viewport %dx%d), state %d%s, given %u, "
		    "layer %u@NL@", e->frames + 1, e->draws, e->colour, e->framebuffer, view[2], view[3], into->state,
		    into->side_laid ? " (laid)" : "", function_given[function], e->bound[0]);
	}
}

/* A copy of the box x0,y0..x1,y1 of what is drawn into, into gside_copy on unit 7 (unit 7's texture kept in gside_unit7). */
static void
gside_copy_box(struct eagl *e, int x0, int y0, int x1, int y1)
{
	GLint read = 0, draw = 0;
	GLboolean boxed = glIsEnabled(GL_SCISSOR_TEST);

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
}

/* The box a draw at hand covers: its viewport, its scissor and its corners (through m, if any). False if empty. */
static bool
gside_box(struct eagl *e, const GLfloat *m, int *x0, int *y0, int *x1, int *y1)
{
	GLint view[4] = { 0, 0, 0, 0 }, box[4] = { 0, 0, 0, 0 };

	glGetIntegerv(GL_VIEWPORT, view);
	*x0 = view[0] > 0 ? view[0] : 0;
	*y0 = view[1] > 0 ? view[1] : 0;
	*x1 = view[0] + view[2];
	*y1 = view[1] + view[3];
	if (glIsEnabled(GL_SCISSOR_TEST)) {
		glGetIntegerv(GL_SCISSOR_BOX, box);
		*x0 = box[0] > *x0 ? box[0] : *x0;
		*y0 = box[1] > *y0 ? box[1] : *y0;
		*x1 = box[0] + box[2] < *x1 ? box[0] + box[2] : *x1;
		*y1 = box[1] + box[3] < *y1 ? box[1] + box[3] : *y1;
	}
	if (m != NULL) {
		gside_bounds(e, m, view, x0, y0, x1, y1);
	}
	return *x1 > *x0 && *y1 > *y0;
}

/* A group's layers of other matrices (texture name: CoreAnimation's), made if asked; NULL if it has none. */
static struct gside_more *
gside_more_of(struct group_texture *g, GLuint name, bool make)
{
	struct gside_more *m = g->side_more != 0 ? &gside_more[g->side_more - 1] : NULL;

	if (m != NULL && m->group == name) {
		return m;
	}
	if (!make) {
		return NULL;
	}
	m = &gside_more[gside_more_next % GSIDE_MORE];          /* (the oldest: its group, if any, loses them) */
	g->side_more = (uint8_t)(gside_more_next % GSIDE_MORE + 1);
	gside_more_next++;
	m->group = name;
	m->n = 0;
	m->w = m->h = 0;
	return m;
}

/* group_draw_end(): after the lay's first layer, the group's others - each over a copy of what is now behind */
static void
gside_more_lay(struct eagl *e)
{
	struct gside_more *m = gside_more_at;
	GLint unit7 = gside_unit7;

	(void)e;
	for (int i = 0; m != NULL && i < m->n; i++) {
		gside_copy_box(e, gside_more_box[0], gside_more_box[1], gside_more_box[2], gside_more_box[3]);
		gside_unit7 = unit7;            /* (gside_copy_box() notes unit 7 anew: ours now) */
		glActiveTexture(GL_TEXTURE0);
		(glBindTexture)(GL_TEXTURE_2D, m->side[i]);
		glActiveTexture(GL_TEXTURE0 + e->unit);
		glUniform4fv(gside_over_colours, 5, m->colours[i]);
		if (gside_indices == NULL) {
			glDrawArrays(gside_mode, gside_first, gside_count);
		} else {
			glDrawElements(gside_mode, gside_count, gside_type, gside_indices);
		}
	}
	gside_more_at = NULL;
}

/*
 * A vcm draw (CoreAnimation's colour matrix over what is behind) whose layer is a group with vibrant layers beside it:
 * the group's own layers are inside that layer, over it - the expanded flashlight slider's bottom segment (its fill).
 * gside_vcm_note() before the draw notes the group; gside_vcm_after() draws its layers over the target after it.
 */
static struct group_texture *gside_vcm_group;
static GLuint gside_vcm_name;

static void
gside_vcm_note(struct eagl *e)
{
	unsigned function = ca_context != NULL ? *(*(uint8_t **)((char *)ca_context + 0x10) + 0x10) : 90;
	struct group_texture *g;

	gside_vcm_group = NULL;
	if (!gside_on || fetch_offered || e->program != 0 || function != FUNCTION_VIBRANT_MATRIX || function_given[function] != 20 ||
	    e->bound[0] == 0 || e->bound[0] == e->colour || e->framebuffer == 0 || group_of(e, e->colour) != NULL) {
		return;                 /* (into a group: as before) */
	}
	if ((g = group_of(e, e->bound[0])) != NULL && g->state == GROUP_SIDE && g->side != 0) {
		gside_vcm_group = g;
		gside_vcm_name = e->bound[0];
	}
}

static void
gside_vcm_after(struct eagl *e)
{
	static const GLfloat identity[16] = { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1 };
	static unsigned said;
	struct group_texture *g = gside_vcm_group;
	struct gside_more *m;
	GLint program = 0, unit7 = 0, en[3], width = 1, height = 1, x0, y0, x1, y1;
	GLboolean blend;
	GLfloat texmat[4] = { 1, 1, 0, 0 };

	gside_vcm_group = NULL;
	if (g == NULL || !gside_programs(e) || !gside_box(e, e->matrix, &x0, &y0, &x1, &y1)) {
		return;
	}
	glGetIntegerv(0x8b8d, &program);      /* GL_CURRENT_PROGRAM */
	blend = glIsEnabled(GL_BLEND);
	glActiveTexture(GL_TEXTURE0);
	(glBindTexture)(GL_TEXTURE_2D, g->side);
	glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_WIDTH, &width);
	glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_HEIGHT, &height);
	texmat[0] = 1.f / (GLfloat)(width > 0 ? width : 1);
	texmat[1] = 1.f / (GLfloat)(height > 0 ? height : 1);
	glActiveTexture(GL_TEXTURE0 + GSIDE_UNIT);
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &unit7);
	glActiveTexture(GL_TEXTURE0 + e->unit);
	for (GLuint i = 0; i < 3; i++) {
		glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &en[i]);
	}
	glUseProgram(gside_over);
	glUniformMatrix4fv(gside_over_matrix, 1, 0, e->matrix != NULL ? e->matrix : identity);
	glUniform4fv(gside_over_texmat, 1, texmat);
	glUniform1i(gside_over_behind, GSIDE_UNIT);
	glUniform2f(gside_over_origin, (GLfloat)x0, (GLfloat)y0);
	glDisable(GL_BLEND);            /* (the program blends) */
	m = gside_more_of(g, gside_vcm_name, false);
	for (int i = -1; i < (m != NULL ? m->n : 0); i++) {
		gside_copy_box(e, x0, y0, x1, y1);
		glActiveTexture(GL_TEXTURE0);
		(glBindTexture)(GL_TEXTURE_2D, i < 0 ? g->side : m->side[i]);
		glActiveTexture(GL_TEXTURE0 + e->unit);
		glUniform4fv(gside_over_colours, 5, i < 0 ? g->colours : m->colours[i]);
		if (gside_indices == NULL) {
			glDrawArrays(gside_mode, gside_first, gside_count);
		} else {
			glDrawElements(gside_mode, gside_count, gside_type, gside_indices);
		}
	}
	g->side_laid = 1;
	if (said++ < 4) {
		say("redwood-gl: groupside: frame %u: group %u is the layer of a vcm draw: its vibrant layers over it (%d,%d %dx%d)@NL@",
		    e->frames + 1, gside_vcm_name, x0, y0, x1 - x0, y1 - y0);
	}
	/* CoreAnimation's state again */
	glActiveTexture(GL_TEXTURE0 + GSIDE_UNIT);
	(glBindTexture)(GL_TEXTURE_2D, (GLuint)unit7);
	glActiveTexture(GL_TEXTURE0);
	glBindTexture(GL_TEXTURE_2D, e->bound[0]);
	glActiveTexture(GL_TEXTURE0 + e->unit);
	if (blend) {
		glEnable(GL_BLEND);
	}
	glUseProgram((GLuint)program);
	(void)en;
}

/*
 * A draw that only cuts out of the target (blending GL_ZERO, ...: CoreAnimation's rounded-corner cut) lays no group, whatever
 * is still bound on unit 0 - the expanded flashlight slider cut its corners with a segment's group left bound, and the
 * group's plates were drawn in the corners (white caps).
 */
static bool
gside_cut(void)
{
	GLint src = GL_ONE;

	if (!glIsEnabled(GL_BLEND)) {
		return false;
	}
	glGetIntegerv(GL_BLEND_SRC_RGB, &src);
	return src == 0;               /* GL_ZERO */
}

/*
 * group_draw_begin() with no fetch: -1 for a draw that is none of ours (the rest of group_draw_begin() then), 2 for
 * one of ours: our draw is made now with CoreAnimation's arrays, group_draw_end() after it, and then CoreAnimation's
 * own draw as it would have been made - for a vcm draw into a group, its coverage into the side first; for a group
 * with a side drawn onto something, its plates over what is behind first.
 */
static int
gside_begin(struct eagl *e, unsigned function, struct group_texture *into, GLint enabled[4])
{
	static const GLfloat identity[16] = { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1 };
	static uint8_t said_function[256];
	struct group_texture *from = NULL;
	GLfloat matrix[16], texmat[4] = { 1, 1, 0, 0 };
	int x0, y0, x1, y1;

	if (e->program == 0 && function == FUNCTION_VIBRANT_MATRIX && function_given[function] == 20 && e->bound[0] != 0 &&
	    e->bound[0] != e->colour && into != NULL) {
		/* a vibrant layer drawn into a group: its coverage, beside it, where the group holds nothing */
		GLint width = 1, height = 1, tw = 0, th = 0, binding = 0;
		GLfloat clear[4] = { 0, 0, 0, 0 };
		bool anew = into->state != GROUP_SIDE || into->side_laid, fresh = false;
		struct gside_more *more = NULL;
		int layer = -1;
		GLuint side;

		if (!anew && memcmp(into->colours, function_values[function], sizeof(into->colours)) != 0) {
			/* a layer of another matrix: kept beside the group too, by itself */
			if ((more = gside_more_of(into, e->colour, true)) != NULL) {
				for (int i = 0; i < more->n && layer < 0; i++) {
					layer = memcmp(more->colours[i], function_values[function], sizeof(more->colours[i])) == 0 ? i : -1;
				}
				if (layer < 0 && more->n < GSIDE_LAYERS) {
					layer = more->n++;
					fresh = true;
					memcpy(more->colours[layer], function_values[function], sizeof(more->colours[layer]));
				}
			}
			if (layer < 0) {
				if (gside_missed++ < 4) {
					say("redwood-gl: groupside: frame %u: group %u gets vibrant layers of too many matrices: this one as before@NL@",
					    e->frames + 1, e->colour);
				}
				return -1;
			}
		}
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
			anew = true;
		}
		if (anew) {
			layer = -1;             /* (a new start: the other layers are gone too) */
			if ((more = gside_more_of(into, e->colour, false)) != NULL) {
				more->n = 0;
			}
		}
		if (layer >= 0 && tw > 0 && th > 0 && (fresh || more->w != tw || more->h != th)) {
			if (more->side[layer] == 0) {
				glGenTextures(1, &more->side[layer]);
			}
			(glBindTexture)(GL_TEXTURE_2D, more->side[layer]);
			glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, tw, th, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
			glTexParameteri(GL_TEXTURE_2D, 0x2801, 0x2601);
			glTexParameteri(GL_TEXTURE_2D, 0x2800, 0x2601);
			glTexParameteri(GL_TEXTURE_2D, 0x2802, 0x812f);
			glTexParameteri(GL_TEXTURE_2D, 0x2803, 0x812f);
			if (more->w != tw || more->h != th) {
				more->n = layer + 1;    /* (the others were of another size: started anew when they come) */
				more->w = tw;
				more->h = th;
			}
			fresh = true;
		}
		(glBindTexture)(GL_TEXTURE_2D, (GLuint)binding);
		glActiveTexture(GL_TEXTURE0 + e->unit);
		side = layer >= 0 ? more->side[layer] : into->side;
		if (tw <= 0 || th <= 0 || side == 0 || !gside_box(e, e->matrix, &x0, &y0, &x1, &y1)) {
			return -1;
		}
		clear_now(e);
		/* where the group holds something: a copy of its box */
		gside_copy_box(e, x0, y0, x1, y1);
		glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &gside_read);
		glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &gside_draw);
		glBindFramebuffer(GL_FRAMEBUFFER, gside_fb);
		(glFramebufferTexture2D)(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, side, 0);
		if (anew || fresh) {
			GLboolean boxed = glIsEnabled(GL_SCISSOR_TEST);

			glGetFloatv(GL_COLOR_CLEAR_VALUE, clear);
			glDisable(GL_SCISSOR_TEST);
			glClearColor(0, 0, 0, 0);
			glClear(GL_COLOR_BUFFER_BIT);
			glClearColor(clear[0], clear[1], clear[2], clear[3]);
			if (boxed) {
				glEnable(GL_SCISSOR_TEST);
			}
			if (anew) {
				memcpy(into->colours, function_values[function], sizeof(into->colours));
				into->side_laid = 0;
			}
		}
		texmat[0] = 1.f / (GLfloat)(width > 0 ? width : 1);
		texmat[1] = 1.f / (GLfloat)(height > 0 ? height : 1);
		glUseProgram(gside_cover);
		glUniformMatrix4fv(gside_cover_matrix, 1, 0, e->matrix != NULL ? e->matrix : identity);
		glUniform4fv(gside_cover_texmat, 1, texmat);
		glUniform1i(gside_cover_behind, GSIDE_UNIT);
		glUniform2f(gside_cover_origin, (GLfloat)x0, (GLfloat)y0);
		e->group_blend = glIsEnabled(GL_BLEND);
		glGetIntegerv(GL_BLEND_SRC_RGB, &e->group_blend_func[0]);
		glGetIntegerv(GL_BLEND_DST_RGB, &e->group_blend_func[1]);
		glGetIntegerv(GL_BLEND_SRC_ALPHA, &e->group_blend_func[2]);
		glGetIntegerv(GL_BLEND_DST_ALPHA, &e->group_blend_func[3]);
		glEnable(GL_BLEND);
		glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
		if (gside_kept++ < 4) {
			say("redwood-gl: groupside: frame %u: a vibrant layer drawn into group %u (%dx%d): its coverage kept beside it%s@NL@",
			    e->frames + 1, e->colour, tw, th, anew ? " (started)" : "");
		}
		into->state = GROUP_SIDE;
		gside_end = 1 | 4;
	} else if (e->program != 0 && e->bound[0] != 0 && e->bound[0] != e->colour && (from = group_of(e, e->bound[0])) != NULL &&
	    from->state == GROUP_SIDE && from->side != 0 && !gside_cut()) {
		/* a group with a side drawn onto something: its plates first */
		if (!(function == 1 || function == 3) || !group_uniform(e, "vertex_matrix", matrix) || !gside_programs(e)) {
			if (gside_missed++ < 8) {
				say("redwood-gl: groupside: frame %u: group %u, with vibrant layers beside it, drawn by program %u with function %u "
				    "(not img/cim, or no vertex_matrix): without them@NL@", e->frames + 1, e->bound[0], e->program, function);
			}
			return -1;
		}
		if (function < 256 && !said_function[function]) {
			said_function[function] = 1;
			say("redwood-gl: groupside: a group with vibrant layers beside it is drawn with function %u (program %u): the layers "
			    "first@NL@", function, e->program);
		}
		if (!group_uniform(e, "texmat0", texmat)) {
			texmat[0] = texmat[1] = 1;
		}
		if (!gside_box(e, matrix, &x0, &y0, &x1, &y1)) {
			return -1;              /* (nothing of it is drawn) */
		}
		clear_now(e);
		gside_copy_box(e, x0, y0, x1, y1);
		/* the side on unit 0, for this draw */
		glActiveTexture(GL_TEXTURE0);
		(glBindTexture)(GL_TEXTURE_2D, from->side);
		glActiveTexture(GL_TEXTURE0 + e->unit);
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
			say("redwood-gl: groupside: frame %u: group %u drawn into %u, its vibrant layers first over a copy of %d,%d %dx%d@NL@",
			    e->frames + 1, e->bound[0], e->colour, x0, y0, x1 - x0, y1 - y0);
		}
		from->side_laid = 1;
		if (into != NULL && into->state != GROUP_SIDE) {
			into->state = GROUP_NONE;       /* (something is drawn into it now) */
		}
		gside_end = 2 | 4;
		if ((gside_more_at = gside_more_of(from, e->bound[0], false)) != NULL && gside_more_at->n > 0) {
			gside_more_box[0] = x0;         /* (its other layers after this draw: group_draw_end()) */
			gside_more_box[1] = y0;
			gside_more_box[2] = x1;
			gside_more_box[3] = y1;
			gside_end |= 8;
		}
	} else {
		return -1;
	}
	/*
	 * (CoreAnimation's arrays as they are: one it has not enabled is its constant value for our program too - enabling it
	 * would read whatever its last pointer was; a draw of function 13 crashed in Mesa so)
	 */
	for (GLuint i = 0; i < 3; i++) {
		enabled[i] = 1;
	}
	return 2;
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
		plain = plain_draw_begin(e, enabled);''', '''	} else if ((gside_mode = mode, gside_first = first, gside_count = count, gside_indices = NULL, gside_type = 0,
	    gside_grouped = group_draw_begin(e, enabled)) == 1) {
		glDrawArrays(mode, first, count);
		group_draw_end(e, enabled);
	} else {
		if (gside_grouped == 2) {
			glDrawArrays(mode, first, count);       /* lavender (patch_groupside.py): the group's vibrant layer, then the group */
			group_draw_end(e, enabled);
		}
		gside_vcm_note(e);     /* lavender (patch_groupside.py) */
		plain = plain_draw_begin(e, enabled);''')
sub('''	} else if (group_draw_begin(e, enabled)) {
		glDrawElements(mode, count, type, indices);
		group_draw_end(e, enabled);
	} else {
		plain = plain_draw_begin(e, enabled);''', '''	} else if ((gside_mode = mode, gside_first = 0, gside_count = count, gside_indices = indices, gside_type = type,
	    gside_grouped = group_draw_begin(e, enabled)) == 1) {
		glDrawElements(mode, count, type, indices);
		group_draw_end(e, enabled);
	} else {
		if (gside_grouped == 2) {
			glDrawElements(mode, count, type, indices);     /* lavender (patch_groupside.py): the group's vibrant layer, then the group */
			group_draw_end(e, enabled);
		}
		gside_vcm_note(e);     /* lavender (patch_groupside.py) */
		plain = plain_draw_begin(e, enabled);''')

# after a vcm draw whose layer is a group with vibrant layers beside it: those layers over it
sub('''ablated:
		if (plain) {
			plain_draw_end(e, enabled);
		}
	}''', '''ablated:
		if (plain) {
			plain_draw_end(e, enabled);
		}
		gside_vcm_after(e);     /* lavender (patch_groupside.py) */
	}''', 2)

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
