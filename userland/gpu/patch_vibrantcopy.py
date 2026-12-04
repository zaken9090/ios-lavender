"""lavender: CoreAnimation's "vcm" (vibrantColorMatrix) without EXT_shader_framebuffer_fetch (eagl.c, glvcopy).

The Phone app's tab bar (Favorites, Recents, Contacts: a translucent, blurred bar) showed its unselected icons not
at all, only their grey labels; on the Keypad tab (an opaque bar) and selected (blue) they were there. Those
icons are vibrant layers: CoreAnimation draws the template icon into a group (a light glyph) and then lays the
group over the bar with its function 45 "vcm", no program - the colour matrix applied to what is behind, by the
layer's opacity (see the comment at FUNCTION_VIBRANT_MATRIX). eagl draws that with a program of its own that
reads what is behind with EXT_shader_framebuffer_fetch - and the a5xx (fd5) has no framebuffer fetch, so every
run has glfetch=0 (docs/GPU-PLAN.md): the vibrant program is never used and plain_draw_begin() draws the group
"as the picture it is given" (glcensus=1: "45 vcm kind 1 x6" a frame, 6 tab-bar items) - a light glyph over a
light bar, which is nothing to see. The lock screen's vibrant gradient and clock went the same way.

Here, with no fetch (glfetch=0, or the fetch program not made), a vcm draw is made so instead: what is behind
the draw (the scissor box, else the viewport, within the viewport) is copied by the GPU (glBlitFramebuffer from
the framebuffer drawn into) into a texture of ours, which our program reads at gl_FragCoord on unit 7; the
arithmetic is the fetch program's (vibrant_fragment, with patch_blurcolour.py's premultiplied ending):
behind unpremultiplied, times the matrix plus the bias, clamped, premultiplied, and mixed with behind by the
layer's opacity; blending off for the draw (the program blends), put back after; unit 7's texture, the
framebuffer bindings and the scissor put back. No loss: the same result the fetch program gives, from an exact
copy (BGRA8 like the canvas). Cost: one copy of the draw's box per vcm draw (an icon: 70 x 70).
Only for layers boxed to a small part of the target (scissor on, at most a quarter of the viewport: the tab-bar
icons). The lock screen's vcm layers cover the whole screen, and there what is behind them is black - the
poster's red gradient is the layer itself (trace: the display painted black, then a no-program draw of a
1125x2436 layer that holds the gradient): the matrix of black came out black (all black, light-grey clock),
where an iPhone shows the gradient. Those stay as before (as the picture) until a trace says what they are:
with gltrace_place a listed no-program draw now also writes "gl-at:     no program: function N, numbers: ..."
and for vcm "gl-at:     vcm: box ... : over a copy / as the picture".
2026-12-04 (kx93-kx99): understood. The lock screen's full-screen vcm layer is the MASK of the toning (red where
opaque at the top, clear at the bottom); what it tones is what is behind - the wallpaper. Drawn as the picture,
its mask's colour was shown: the "red-black poster" while the wallpaper was not loaded yet, a red veil over it
after. And a partial redraw of the status bar (a vcm layer boxed to 64x32 .. 544x256) took the copy where the
full frames took the picture: the black / navy boxes around the network indicator, the battery, the clock.
With the copy for every vcm draw (kx99) the lock screen is the wallpaper toned, the clock vibrant, no boxes -
as on an iPhone; before the wallpaper is loaded it is black, as is the home screen then.
Boot-args: the copy for all is the default; glvcopy=1 only for small boxes (the first try), glvcopy=0 as the picture for all. glcensus=1 counts the copied ones as "drawn
with our program for a colour matrix over what is behind".

usage: python patch_vibrantcopy.py EAGL_C   (after patch_memo.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


VCOPY = r'''/*
 * lavender (patch_vibrantcopy.py): "vcm" with no framebuffer fetch - what is behind the draw copied by the GPU
 * into a texture of ours (on unit 7), read at gl_FragCoord; the arithmetic of vibrant_fragment.
 */
#define VCOPY_UNIT      7
static int vcopy_on = 2;                /* boot-arg glvcopy=0 / glvcopy=1 */
static struct eagl *vcopy_e;
static GLuint vcopy_program, vcopy_tex;
static GLint vcopy_matrix, vcopy_colours, vcopy_behind, vcopy_origin;
static GLsizei vcopy_w, vcopy_h;
static bool vcopy_bound;

static const char vcopy_fragment[] =
    "#version 300 es@NL@"
    "uniform lowp sampler2D texture0;@NL@"
    "uniform highp sampler2D behind_tex;@NL@"
    "uniform highp vec2 behind_origin;@NL@"
    "uniform mediump vec4 colours[5];@NL@"
    "in lowp vec4 color;@NL@"
    "in highp vec2 texcoord;@NL@"
    "out highp vec4 result;@NL@"
    "void main() {@NL@"
    "  mediump vec4 layer = color * texture(texture0, texcoord / vec2(textureSize(texture0, 0)));@NL@"
    "  ivec2 at = clamp(ivec2(gl_FragCoord.xy - behind_origin), ivec2(0), textureSize(behind_tex, 0) - 1);@NL@"
    "  highp vec4 behind = texelFetch(behind_tex, at, 0), s = behind;@NL@"
    "  s.rgb = s.rgb / max(s.a, .005);@NL@"
    "  s = clamp(s.r * colours[0] + s.g * colours[1] + s.b * colours[2] + s.a * colours[3] + colours[4], 0., 1.);@NL@"
    "  s.rgb *= s.a;@NL@"
    "  result = mix(behind, behind.a > 0. ? s : vec4(0.), layer.a);@NL@"
    "}@NL@";

/* A vcm draw about to be made with our program over a copy of what is behind it: true if it can be. */
static bool
vcopy_begin(struct eagl *e, GLint enabled[4])
{
	static const GLfloat identity[16] = { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1 };
	GLint view[4] = { 0, 0, 0, 0 }, box[4] = { 0, 0, 0, 0 }, read = 0, draw = 0;
	GLboolean boxed;
	int x0, y0, x1, y1;

	if (!vcopy_on || e->framebuffer == 0 || e->colour == 0) {
		return false;
	}
	if (vcopy_e != e) {
		vcopy_e = e;                    /* (another context: its own names) */
		vcopy_program = vcopy_tex = 0;
		vcopy_w = vcopy_h = 0;
	}
	if (vcopy_program == 0) {
		GLint good = 0;

		vcopy_program = plain_program(vcopy_fragment, "a colour matrix over what is behind, read from a copy of it");
		glGetProgramiv(vcopy_program, GL_LINK_STATUS, &good);
		if (!good) {
			vcopy_on = 0;
			return false;
		}
		vcopy_matrix = glGetUniformLocation(vcopy_program, "vertex_matrix");
		vcopy_colours = glGetUniformLocation(vcopy_program, "colours");
		vcopy_behind = glGetUniformLocation(vcopy_program, "behind_tex");
		vcopy_origin = glGetUniformLocation(vcopy_program, "behind_origin");
	}
	/* what is behind: the scissor box (CoreAnimation's: the layer's), else the viewport */
	boxed = glIsEnabled(GL_SCISSOR_TEST);
	glGetIntegerv(GL_VIEWPORT, view);
	x0 = view[0] > 0 ? view[0] : 0;
	y0 = view[1] > 0 ? view[1] : 0;
	x1 = view[0] + view[2];
	y1 = view[1] + view[3];
	if (boxed) {
		glGetIntegerv(GL_SCISSOR_BOX, box);
		x0 = box[0] > x0 ? box[0] : x0;
		y0 = box[1] > y0 ? box[1] : y0;
		x1 = box[0] + box[2] < x1 ? box[0] + box[2] : x1;
		y1 = box[1] + box[3] < y1 ? box[1] + box[3] : y1;
	}
	if (trace_listed) {
		say("gl-at:     vcm: box %d,%d to %d,%d (scissor %s) of a viewport %dx%d: %s@NL@", x0, y0, x1, y1, boxed ? "on" : "off",
		    view[2], view[3], x1 <= x0 || y1 <= y0 ? "empty" : vcopy_on == 2 || (boxed && (int64_t)(x1 - x0) * (y1 - y0) * 4 <=
		    (int64_t)view[2] * view[3]) ? "over a copy of what is behind" : "as the picture (not boxed to a small part)");
	}
	if (x1 <= x0 || y1 <= y0) {
		return false;                   /* (nothing of it is drawn anyway) */
	}
	if (vcopy_on != 2 && (!boxed || (int64_t)(x1 - x0) * (y1 - y0) * 4 > (int64_t)view[2] * view[3])) {
		/*
		 * Only a layer boxed to a small part of the target (the scissor: a tab-bar icon, 70 x 70). The lock
		 * screen's vcm layers cover the whole screen, and what is behind them is black there (the poster's
		 * gradient is the layer itself): the matrix of black is black, where an iPhone shows the gradient.
		 * (glvcopy=1 only: the default is the copy for all - see this patch's notes of 2026-12-04.)
		 */
		return false;
	}
	glActiveTexture(GL_TEXTURE0 + VCOPY_UNIT);
	if (vcopy_tex == 0 || x1 - x0 > vcopy_w || y1 - y0 > vcopy_h) {
		GLsizei w = x1 - x0 > vcopy_w ? (GLsizei)((x1 - x0 + 63) & ~63) : vcopy_w;
		GLsizei h = y1 - y0 > vcopy_h ? (GLsizei)((y1 - y0 + 63) & ~63) : vcopy_h;

		if (vcopy_tex == 0) {
			glGenTextures(1, &vcopy_tex);
		}
		(glBindTexture)(GL_TEXTURE_2D, vcopy_tex);
		glTexImage2D(GL_TEXTURE_2D, 0, GL_BGRA, w, h, 0, GL_BGRA, GL_UNSIGNED_BYTE, NULL);
		glTexParameteri(GL_TEXTURE_2D, 0x2801, GL_NEAREST);    /* min, mag filter; clamp to edge */
		glTexParameteri(GL_TEXTURE_2D, 0x2800, GL_NEAREST);
		glTexParameteri(GL_TEXTURE_2D, 0x2802, 0x812f);
		glTexParameteri(GL_TEXTURE_2D, 0x2803, 0x812f);
		vcopy_w = w;
		vcopy_h = h;
	} else {
		(glBindTexture)(GL_TEXTURE_2D, vcopy_tex);
	}
	vcopy_bound = true;                     /* (plain_draw_end() puts CoreAnimation's back) */
	glActiveTexture(GL_TEXTURE0 + e->unit);
	/* the copy: from what is drawn into, through a framebuffer of ours */
	glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &read);
	glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
	if (e->writer == 0) {
		glGenFramebuffers(1, &e->writer);
	}
	glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)draw);
	glBindFramebuffer(GL_DRAW_FRAMEBUFFER, e->writer);
	(glFramebufferTexture2D)(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, vcopy_tex, 0);
	if (boxed) {
		glDisable(GL_SCISSOR_TEST);
	}
	glBlitFramebuffer(x0, y0, x1, y1, 0, 0, x1 - x0, y1 - y0, GL_COLOR_BUFFER_BIT, GL_NEAREST);
	if (boxed) {
		glEnable(GL_SCISSOR_TEST);
	}
	glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
	glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
	/* the draw */
	glUseProgram(vcopy_program);
	glUniformMatrix4fv(vcopy_matrix, 1, 0, e->matrix != NULL ? e->matrix : identity);
	glUniform4fv(vcopy_colours, 5, function_values[FUNCTION_VIBRANT_MATRIX]);
	glUniform1i(vcopy_behind, VCOPY_UNIT);
	glUniform2f(vcopy_origin, (GLfloat)x0, (GLfloat)y0);
	if (glIsEnabled(GL_BLEND)) {
		e->blended = 1;                 /* the program blends (plain_draw_end() turns it on again) */
		glDisable(GL_BLEND);
	}
	for (GLuint i = 0; i < 3; i++) {
		glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &enabled[i]);
		if (!enabled[i]) {
			glEnableVertexAttribArray(i);
		}
	}
	return true;
}

static bool
plain_draw_begin(struct eagl *e, GLint enabled[4])
{'''.replace('@NL@', NL)
assert chr(92) + 'n' not in VCOPY.replace(NL, '')

sub('''static bool
plain_draw_begin(struct eagl *e, GLint enabled[4])
{''', VCOPY)
sub('''	e->blended = 0;
	if (e->bound[0] != 0 && plain_draws != 3 && function < 90 && ((function == FUNCTION_VIBRANT_MATRIX && fetch_offered) ||''', '''	e->blended = 0;
	if (e->bound[0] != 0 && plain_draws != 3 && function == FUNCTION_VIBRANT_MATRIX && function_given[function] == 20 &&
	    (!fetch_offered || e->no_vibrant) && vcopy_begin(e, enabled)) {
		census_draw(e, function, CENSUS_VIBRANT);       /* lavender: patch_vibrantcopy.py - no fetch: a copy */
		return true;
	}
	if (e->bound[0] != 0 && plain_draws != 3 && function < 90 && ((function == FUNCTION_VIBRANT_MATRIX && fetch_offered) ||''')
sub('''		e->vblur_bound = false;
	}
	glUseProgram(0);
	if (e->blended) {''', '''		e->vblur_bound = false;
	}
	if (vcopy_bound) {
		/* lavender (patch_vibrantcopy.py): unit 7's texture back as CoreAnimation had it */
		glActiveTexture(GL_TEXTURE0 + VCOPY_UNIT);
		glBindTexture(GL_TEXTURE_2D, e->bound[VCOPY_UNIT]);
		glActiveTexture(GL_TEXTURE0 + e->unit);
		vcopy_bound = false;
	}
	glUseProgram(0);
	if (e->blended) {''')
sub('''		fetch_offered = strstr(arguments, "glfetch=0") == NULL;
''', '''		fetch_offered = strstr(arguments, "glfetch=0") == NULL;
		vcopy_on = strstr(arguments, "glvcopy=0") != NULL ? 0 : strstr(arguments, "glvcopy=1") != NULL ? 1 : 2;   /* lavender: patch_vibrantcopy.py */
''')
# gltrace_place: of a listed draw with no program, CoreAnimation's function and its numbers (what vcm is given)
sub('''	if (e->program == 0) {
		e->line.vrd += function == FUNCTION_VARIABLE_DOWNSAMPLE;''', '''	if (trace_listed && e->program == 0) {
		char numbers[200] = "";
		size_t used = 0;

		for (unsigned i = 0; function < 90 && i < function_given[function] && used < sizeof(numbers) - 16; i++) {
			used += (size_t)snprintf(numbers + used, sizeof(numbers) - used, " %.3g", (double)function_values[function][i]);
		}
		say("gl-at:     no program: function %u (\\"%s\\"), numbers:%s@NL@", function, census_name(function),
		    numbers[0] ? numbers : " none");          /* lavender: patch_vibrantcopy.py */
	}
	if (e->program == 0) {
		e->line.vrd += function == FUNCTION_VARIABLE_DOWNSAMPLE;'''.replace('@NL@', NL))
open(path, 'w', newline='\n').write(s)
print('ok')
