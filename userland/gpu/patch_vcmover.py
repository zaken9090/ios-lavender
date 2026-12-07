"""lavender: "vcm" (vibrantColorMatrix) lays its colour OVER what is behind (eagl.c, glvcmover).

The App Library's group tiles were grey, darker and duller than the blurred wallpaper around them, and
once, after an app was closed with the swipe, bright: a frame that was right. CoreAnimation draws each
tile as a vcm layer - a colour matrix over what is behind the tile. Its matrix there (run al1):

    r' = .995 r + .409 g + .080 b + .304       (the same for g', b': a lighter, less saturated colour)
    a' = .83 - .83 (.299 r + .587 g + .114 b)   (an opacity that falls as what is behind gets lighter)

over the wallpaper's 149,111,76 gives the colour 255,248,220 at an opacity of .445: a light veil that
lightens dark backgrounds and leaves light ones (over white its opacity is 0). eagl wrote that colour,
premultiplied (114,110,98, alpha 114), INSTEAD of what was behind: the display does not use alpha, so
the tile showed 114,110,98, and over a light background a matrix like this one would give black. Laid
over what is behind (premultiplied: the colour plus what is behind times one minus its opacity) the
tile is 197,172,140 - lighter than the page, as the folderLight recipe (blur, saturation 1.8,
brightness +.12) and the one bright frame say. The frame that was right was CoreAnimation's own
program drawing that colour over the page (frame 2817 of run al1).

Every vcm program (vibrant_fragment, group_over_fragment and patch_vibrantcopy.py's vcopy_fragment)
gets "+ behind * (1 - s.a)". A matrix that keeps the opacity (alpha row 0 0 0 1, nothing added: the
lock screen's toning) gives the same as before. Boot-arg glvcmover=0: as before (the colour instead
of what is behind). The first matrices that make an opacity of their own are written to the log once
each ("vcm makes an opacity of its own").

usage: python patch_vcmover.py EAGL_C   (after patch_vibrantcopy.py and patch_coordarg.py in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


# the three programs: over, and their texts writable (glvcmover=0 blanks the "over" out at the start)
OVER = ' + behind * (1. - s.a)'
sub('''    "  result = mix(behind, behind.a > 0. ? s : vec4(0.), layer.a);@NL@"'''.replace('@NL@', NL),
    '''    "  result = mix(behind, behind.a > 0. ? s''' + OVER + ''' : vec4(0.), layer.a);@NL@"'''.replace('@NL@', NL), 3)
for name in ['vibrant_fragment', 'group_over_fragment', 'vcopy_fragment']:
    sub('static const char ' + name + '[] =', 'static char ' + name + '[] =        /* (lavender: writable, patch_vcmover.py) */')

# the boot-arg
sub('''		coord_arg_on = strstr(arguments, "glcoordarg=0") == NULL;       /* lavender: patch_coordarg.py */''',
    '''		coord_arg_on = strstr(arguments, "glcoordarg=0") == NULL;       /* lavender: patch_coordarg.py */
		if (strstr(arguments, "glvcmover=0") != NULL) {                 /* lavender: patch_vcmover.py - as before */
			char *texts[3] = { vibrant_fragment, group_over_fragment, vcopy_fragment };

			for (unsigned i = 0; i < 3; i++) {
				char *over = strstr(texts[i], "''' + OVER + '''");

				if (over != NULL) {
					memset(over, ' ', strlen("''' + OVER + '''"));
				}
			}
			say("redwood-gl: glvcmover=0: vcm's colour instead of what is behind@NL@");
		}'''.replace('@NL@', NL))

# the log: a matrix whose opacity is not the one behind (alpha row other than 0 0 0 1 + 0)
sub('''	glUniform4fv(vcopy_colours, 5, function_values[FUNCTION_VIBRANT_MATRIX]);''',
    '''	glUniform4fv(vcopy_colours, 5, function_values[FUNCTION_VIBRANT_MATRIX]);
	{
		/* lavender (patch_vcmover.py): which matrices make an opacity of their own */
		static GLfloat seen[8][4];
		static unsigned seen_count;
		const GLfloat *v = function_values[FUNCTION_VIBRANT_MATRIX];
		GLfloat alpha[4] = { v[3], v[7], v[11], v[19] };
		bool known = v[3] == 0 && v[7] == 0 && v[11] == 0 && v[15] == 1 && v[19] == 0;

		for (unsigned i = 0; i < seen_count && !known; i++) {
			known = memcmp(seen[i], alpha, sizeof(alpha)) == 0;
		}
		if (!known && seen_count < 8) {
			memcpy(seen[seen_count++], alpha, sizeof(alpha));
			say("redwood-gl: vcm makes an opacity of its own (frame %u draw %u, box %d,%d %dx%d): "
			    "%.3g %.3g %.3g %.3g / %.3g %.3g %.3g %.3g / %.3g %.3g %.3g %.3g / %.3g %.3g %.3g %.3g / %.3g %.3g %.3g %.3g@NL@",
			    e->frames + 1, e->draws, x0, y0, x1 - x0, y1 - y0, v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8], v[9],
			    v[10], v[11], v[12], v[13], v[14], v[15], v[16], v[17], v[18], v[19]);
		}
	}'''.replace('@NL@', NL))

open(path, 'w', newline='\n').write(s)
print('ok')
