"""lavender: gltrace_pixel=X,Y / gltrace_punch=N[,K] - pixel and corner-cut traces (eagl.c, DIAGNOSTIC only).

gltrace_place lists the draws whose vertices touch a box, but CoreAnimation gives many draws in their
own space (a layer's, an offscreen's) and the box misses them. This reads the pixel instead: in the
frames gltrace_at / gltrace_function / gltrace(=FIRST-LAST) pick (gltrace_frames=N), after every draw
into a display-sized target (viewport at least 1000 x 2000) the pixel at X,Y (and at X,H-1-Y, the
same place counted from the other edge) is read, and when either has changed since that target's
last draw the draw's "gl-at:" line is written with a "gl-px:" line of what the pixel is now. Every
draw of those frames is described (any vertex type), so the cost is a read-back per draw (slow).
Not with gltrace_place.

usage: python patch_pixeltrace.py EAGL_C   (after the other eagl patches in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


# the globals and a say() that collects the lines of the draw at hand
sub('''	write(2, line, (size_t)n);
}

static void
eagl_trace(''', '''	write(2, line, (size_t)n);
}

/* lavender (patch_pixeltrace.py, diagnostic): boot-arg gltrace_pixel=X,Y */
static int px_on, px_x, px_y;
static char px_line[2048];              /* the lines of the draw at hand, written only if it changed the pixel */
static size_t px_len;
static uint32_t px_last[2][512];        /* by framebuffer: the pixel at X,Y and at X,H-1-Y after its last draw */
static uint8_t px_known[512];

static void
px_say(const char *format, ...)
{
	va_list ap;
	int n;

	if (px_len >= sizeof(px_line) - 1) {
		return;
	}
	va_start(ap, format);
	n = vsnprintf(px_line + px_len, sizeof(px_line) - px_len, format, ap);
	va_end(ap);
	px_len += n < 0 ? 0 : (size_t)n < sizeof(px_line) - px_len ? (size_t)n : sizeof(px_line) - 1 - px_len;
}

static void
eagl_trace(''')

# every draw of the frames is described (no box, any vertex type), into px_line
sub('''	char textures[160] = "";
	size_t used = 0;

	if (e->arrays[0].pointer == NULL || e->arrays[0].type != GL_FLOAT) {
		return;
	}
	for (GLsizei i = 0; i < count && i < 96; i++) {''', '''	char textures[160] = "";
	size_t used = 0;
	bool floats = e->arrays[0].pointer != NULL && e->arrays[0].type == GL_FLOAT;

	px_len = 0;
	if (!floats && !px_on) {
		return;
	}
	for (GLsizei i = 0; floats && i < count && i < 96; i++) {''')
sub('''	if (low[0] > trace_place[2] || high[0] < trace_place[0] || low[1] > trace_place[3] || high[1] < trace_place[1]) {
		return;
	}
	trace_listed = 1;''', '''	if (!px_on && (low[0] > trace_place[2] || high[0] < trace_place[0] || low[1] > trace_place[3] ||
	    high[1] < trace_place[1])) {
		return;
	}
	trace_listed = 1;''')
sub('''	say("gl-at: frame %u draw %u into %u (texture %u): %s of %d from %g,%g to %g,%g; program %u; textures%s;''',
    '''	(px_on ? px_say : say)("gl-at: frame %u draw %u into %u (texture %u): %s of %d from %g,%g to %g,%g; program %u; textures%s;''')
# the no-program and vcm lines of a listed draw go with it
sub('''		say("gl-at:     no program: function %u''', '''		(px_on ? px_say : say)("gl-at:     no program: function %u''')
sub('''		say("gl-at:     vcm: box''', '''		(px_on ? px_say : say)("gl-at:     vcm: box''')

# after the draw: the pixel
sub('''	trace_listed = 0;
	if (!trace_look || w == 0) {
		return;''', '''	trace_listed = 0;
	if (px_on) {
		uint8_t a[4] = { 0, 0, 0, 0 }, b[4] = { 0, 0, 0, 0 };
		uint32_t va, vb;
		GLuint fb = e->framebuffer;

		glGetIntegerv(GL_VIEWPORT, view);
		if (view[2] < 1000 || view[3] < 2000 || fb >= 512 || px_x >= view[2] || px_y >= view[3]) {
			return;
		}
		glReadPixels(view[0] + px_x, view[1] + px_y, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, a);
		glReadPixels(view[0] + px_x, view[1] + view[3] - 1 - px_y, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, b);
		memcpy(&va, a, 4);
		memcpy(&vb, b, 4);
		if (px_known[fb] && px_last[0][fb] == va && px_last[1][fb] == vb) {
			return;
		}
		px_known[fb] = 1;
		px_last[0][fb] = va;
		px_last[1][fb] = vb;
		for (char *line = px_line, *end; line < px_line + px_len; line = end + 1) {
			end = memchr(line, 10,(size_t)(px_line + px_len - line));
			end = end != NULL ? end : px_line + px_len;
			write(2, line, (size_t)(end - line + (end < px_line + px_len)));     /* (a line a write: long writes are lost) */
		}
		say("gl-px:     frame %u draw %u into %u: at %d,%d now %u %u %u %u; at %d,%d now %u %u %u %u (red green blue alpha)@NL@",
		    e->frames + 1, e->draws, fb, px_x, px_y, a[0], a[1], a[2], a[3], px_x, view[3] - 1 - px_y, b[0], b[1], b[2], b[3]);
		if (punch_frames && (a[3] == 0 || b[3] == 0) && glIsEnabled(GL_BLEND)) {
			GLint source = -1, target = -1;

			glGetIntegerv(GL_BLEND_SRC_RGB, &source);
			glGetIntegerv(GL_BLEND_DST_RGB, &target);
			if (source == 0 && target == 0x302) {
				/* with gltrace_punch: the pixel was cut out; the frames after this are traced in full */
				say("redwood-gl: gltrace_pixel: cut at the pixel; the next %u frames are traced@NL@", punch_frames);
				trace_left = punch_frames;
				punch_frames = 0;
				trace_placed = px_on = 0;
			}
		}
		return;
	}
	if (!trace_look || w == 0) {
		return;'''.replace('@NL@', NL))

# (with gltrace_pixel: the first such draw that cuts the pixel out, instead)
# gltrace_punch=N[,K[,S]]: (S seconds after the start) the Kth draw of 24 corners, at least 500 x 500, into a display-sized target that keeps only what its source's
# alpha covers (blending GL_ZERO, GL_SRC_ALPHA: a rounded layer cutting its corners out) starts a full trace
# of the N frames after it (alone: not with gltrace_at / gltrace_pixel / gltrace_place)
sub("""/* gltrace_place: a line about a draw, if any of its first corners is inside the rectangle (or the rectangle inside them). */
""", """/* lavender (patch_pixeltrace.py, diagnostic): boot-arg gltrace_punch=N[,K] */
static unsigned punch_frames, punch_after = 1;
static uint64_t punch_at;                /* (now_us(): not before) */

static void
punch_check(struct eagl *e, GLenum type, const void *indices, GLint first, GLsizei count)
{
	GLint view[4] = { 0, 0, 0, 0 }, source = -1, target = -1;

	if (px_on || trace_left != 0 || eagl_tracing || count != 24 || now_us() < punch_at || !glIsEnabled(GL_BLEND)) {      /* (24: four rounded corners) */
		return;
	}
	glGetIntegerv(GL_BLEND_SRC_RGB, &source);
	glGetIntegerv(GL_BLEND_DST_RGB, &target);
	if (source != 0 || target != 0x302) {
		return;
	}
	glGetIntegerv(GL_VIEWPORT, view);
	if (view[2] < 1000 || view[3] < 2000 || e->arrays[0].pointer == NULL || e->arrays[0].type != GL_FLOAT) {
		return;
	}
	float low[2] = { 1e9f, 1e9f }, high[2] = { -1e9f, -1e9f };      /* (a big layer: a menu, not an icon) */
	for (GLsizei i = 0; i < count; i++) {
		unsigned vertex = indices == NULL ? (unsigned)(first + i) : type == GL_UNSIGNED_SHORT ?
		    ((const uint16_t *)indices)[i] : type == GL_UNSIGNED_BYTE ? ((const uint8_t *)indices)[i] :
		    ((const uint32_t *)indices)[i];
		float place[2];

		memcpy(place, (const uint8_t *)e->arrays[0].pointer + (size_t)vertex * (size_t)e->arrays[0].stride, sizeof(place));
		for (unsigned axis = 0; axis < 2; axis++) {
			low[axis] = place[axis] < low[axis] ? place[axis] : low[axis];
			high[axis] = place[axis] > high[axis] ? place[axis] : high[axis];
		}
	}
	if (high[0] - low[0] < 500 || high[1] - low[1] < 500 || --punch_after != 0) {
		return;
	}
	say("redwood-gl: gltrace_punch: frame %u draw %u into %u (program %u): the next %u frames are traced@NL@", e->frames + 1,
	    e->draws, e->framebuffer, e->program, punch_frames);
	trace_left = punch_frames;
	punch_frames = 0;
}

/* gltrace_place: a line about a draw, if any of its first corners is inside the rectangle (or the rectangle inside them). */
""".replace('@NL@', NL))
for first in ['0, NULL, first, count', 'type, indices, 0, count']:
    sub("""	if (trace_placing) {
		trace_placed_draw(e, mode, """ + first + """);""", """	if (punch_frames) {
		punch_check(e, """ + first + """);    /* lavender: patch_pixeltrace.py */
	}
	if (trace_placing) {
		trace_placed_draw(e, mode, """ + first + """);""")

# a shader's text a line a write (the log keeps short writes only)
sub("""	for (size_t at = 0, length = strlen(text); at < length; at += 900) {
		write(2, text + at, length - at < 900 ? length - at : 900);
	}""", """	for (const char *line = text, *end; *line != 0; line = *end != 0 ? end + 1 : end) {      /* lavender: patch_pixeltrace.py */
		end = line + strcspn(line, "@NL@");
		say("redwood-gl: | %.*s@NL@", (int)(end - line > 900 ? 900 : end - line), line);
	}""".replace('@NL@', NL))

sub("""		say("redwood-gl: A SHADER DOES NOT COMPILE (shader %u): %s@NL@", shader, said);""".replace('@NL@', NL),
    """		say("redwood-gl: A SHADER DOES NOT COMPILE (shader %u)@NL@", shader);      /* lavender: patch_pixeltrace.py */
		say_long("what the compiler said", said);""".replace('@NL@', NL))

# the boot-arg
sub('''			trace_placed = 1;
''', '''			trace_placed = 1;
		}
		if ((argument = strstr(arguments, "gltrace_pixel=")) != NULL) {        /* lavender: patch_pixeltrace.py */
			char *end = (char *)argument + 14;

			px_x = (int)strtol(end, &end, 10);
			end += *end == ',';
			px_y = (int)strtol(end, &end, 10);
			px_on = trace_placed = 1;
			say("redwood-gl: gltrace_pixel %d,%d@NL@", px_x, px_y);
		}
		if ((argument = strstr(arguments, "gltrace_punch=")) != NULL) {        /* lavender: patch_pixeltrace.py */
			char *end = (char *)argument + 14;

			punch_frames = (unsigned)strtoul(end, &end, 10);
			punch_after = *end == ',' ? (unsigned)strtoul(end + 1, &end, 10) : 1;
			punch_after = punch_after ? punch_after : 1;
			punch_at = *end == ',' ? now_us() + strtoull(end + 1, NULL, 10) * 1000000 : 0;
			say("redwood-gl: gltrace_punch %u frames after the %uth cut@NL@", punch_frames, punch_after);
'''.replace('@NL@', NL))

open(path, 'w', newline='\n').write(s)
print('ok')
