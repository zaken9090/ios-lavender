"""lavender: CoreAnimation's shaders that use "coord_arg" without declaring it get it declared (eagl.c).

The menu of a long press on an icon (and other layers with rounded corners over a backdrop) had
black corners outside its rounded shape. CoreAnimation draws such a layer square, cuts its corners
out of the target (blending GL_ZERO, GL_SRC_ALPHA with the corner mask) and adds back, with
blending GL_ONE, GL_ONE, what was behind the corners (a copy made before) times one minus the mask.
The shader of that last draw, as CoreAnimation's OpenGL ES renderer writes it:

    mediump vec2 tc1_0 = clamp(texcoord1_0, coord_arg.xy, coord_arg.zw);

clamps the mask's coordinates to a box, "coord_arg", that it never declares (its Metal renderer
has it as an argument). The shader did not compile, the program did not link, the draw drew
nothing, and the corners stayed cut out: black.

Now a shader whose text uses coord_arg and declares nothing of that name gets
    uniform highp vec4 coord_arg;
    #define coord_arg (coord_arg == vec4(0.0) ? vec4(-1e4, -1e4, 1e4, 1e4) : coord_arg)
ahead of its text: CoreAnimation's box if it gives one (the preprocessor does not expand the name
again inside its own definition, so the inner coord_arg is the uniform), otherwise no clamp (the
mask's coordinates are inside the corner's box anyway). Boot-arg glcoordarg=0: as before.

usage: python patch_coordarg.py EAGL_C   (after the other eagl patches in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int full_precision = 1;''', '''static int full_precision = 1;
static int coord_arg_on = 1;            /* lavender: boot-arg glcoordarg=0 - shaders as CoreAnimation writes them (patch_coordarg.py) */
static const char coord_arg_part[] =
    "uniform highp vec4 coord_arg;@NL@"
    "#define coord_arg (coord_arg == vec4(0.0) ? vec4(-1e4, -1e4, 1e4, 1e4) : coord_arg)@NL@";'''.replace('@NL@', NL))

sub('''		full_precision = strstr(arguments, "glprecision=0") == NULL;''',
    '''		full_precision = strstr(arguments, "glprecision=0") == NULL;
		coord_arg_on = strstr(arguments, "glcoordarg=0") == NULL;       /* lavender: patch_coordarg.py */''')

sub('''	free((void *)e->sources[shader % 64]);
	e->sources[shader % 64] = text;
	glShaderSource(shader, 6, (const GLchar *const[6]){ parts[0], parts[5], parts[1], parts[2], parts[3], parts[4] }, NULL);''',
    '''	free((void *)e->sources[shader % 64]);
	e->sources[shader % 64] = text;
	/* lavender (patch_coordarg.py): a box the text uses and does not declare */
	const char *coord_arg = coord_arg_on && strstr(text, "coord_arg") != NULL &&
	    !text_declares(text, "coord_arg") ? coord_arg_part : "";
	static unsigned coord_arg_said;

	if (coord_arg[0] != 0 && coord_arg_said++ < 4) {
		say("redwood-gl: shader %u uses coord_arg and does not declare it: declared (glcoordarg=0: not)@NL@", shader);
	}
	glShaderSource(shader, 7, (const GLchar *const[7]){ parts[0], parts[5], parts[1], coord_arg, parts[2], parts[3], parts[4] },
	    NULL);'''.replace('@NL@', NL))

# a declaration: "<type> name;" / "<type> a, name;" in a uniform/varying/in/const line
sub('''static GLuint
my_glCreateShader(void *context, GLenum type)''', '''/* lavender (patch_coordarg.py): does a line that starts with "uniform", "varying", "in" or "const" name this? */
static bool
text_declares(const char *text, const char *name)
{
	size_t length = strlen(name);

	for (const char *line = text; *line != 0; line += strcspn(line, "@NL@"), line += *line != 0) {
		const char *end = line + strcspn(line, "@NL@"), *at;

		while (*line == ' ' || *line == '\\t') {
			line++;
		}
		if (strncmp(line, "uniform ", 8) != 0 && strncmp(line, "varying ", 8) != 0 && strncmp(line, "in ", 3) != 0 &&
		    strncmp(line, "const ", 6) != 0) {
			continue;
		}
		for (at = line; (at = strstr(at, name)) != NULL && at < end; at += length) {
			char before = at[-1], after = at[length];

			if ((before == ' ' || before == ',') && (after == ';' || after == ',' || after == ' ' || after == '[')) {
				return true;
			}
		}
	}
	return false;
}

static GLuint
my_glCreateShader(void *context, GLenum type)'''.replace('@NL@', NL))

open(path, 'w', newline='\n').write(s)
print('ok')
