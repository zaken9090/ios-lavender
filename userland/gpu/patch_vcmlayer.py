"""lavender: a "vcm" layer goes over a copy of what is behind only if the layer itself is small (eagl.c, glvcmsize=0: off).

User reports 2026-12-04: black boxes on the lock screen behind the battery, the network indicator and the
clock; a navy box behind the network indicator in the screenshots too (5 boots of 6). patch_vibrantcopy.py
chose its path by the SCISSOR: a vcm draw boxed to a small part of the target went over a copy of what is
behind, a large one was drawn as the picture. The lock screen's poster is a vcm layer the size of the
screen, drawn as the picture in a full frame - but when CoreAnimation redraws only the 64x32 box of the
status bar's searching dots (or the battery, the clock), the same layer comes boxed to that, takes the copy
path, and the box gets the colour matrix of what is behind the poster: the home screen's wallpaper, dimmed
(navy (2,51,81) from its blue; black (0,0,0) while that wallpaper is not loaded yet).

Now the size that counts is the layer's own texture (unit 0): only a layer whose texture is at most a quarter
of the viewport (a tab-bar icon's group, 70 x 70) goes over a copy; a screen-sized layer is the picture,
boxed or not, as in its full frames.

kx93 (2026-12-04, black box in lock0, traced): the status bar's backdrop is a 727 x 413 texture (CoreAnimation
renders what is behind into it first), under a quarter of the viewport; CoreAnimation fills the 64x32 box
opaque black (program 3, blend off) and then draws that texture with vcm. Over a copy of what is behind,
the box got the matrix of the black fill. So a layer whose texture is more than 16 times its box (the box
is a part of a bigger layer: a backdrop or the poster) is the picture too; a tab-bar icon's texture is
about its box.
kx95: the same with a box of 544,0 to 1088,256 (the black half of the status bar around the network
indicator, user report): 717 x 413 is only twice that box. So the texture's own size decides first: more
than 1/16 of the viewport (the backdrops, 650-730 x 413) is the picture; a tab-bar icon (70 x 70) is far below.

usage: python patch_vcmlayer.py EAGL_C   (after patch_vibrantcopy.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int vcopy_on = 1;                /* boot-arg glvcopy=0 */''',
    '''static int vcopy_on = 1;                /* boot-arg glvcopy=0 */
static int vcopy_by_layer = 1;          /* lavender: boot-arg glvcmsize=0 - by the scissor alone (patch_vcmlayer.py) */''')
sub('''		fetch_offered = strstr(arguments, "glfetch=0") == NULL;''',
    '''		fetch_offered = strstr(arguments, "glfetch=0") == NULL;
		vcopy_by_layer = strstr(arguments, "glvcmsize=0") == NULL;     /* lavender: patch_vcmlayer.py */''')
sub('''	if (x1 <= x0 || y1 <= y0) {
		return false;                   /* (nothing of it is drawn anyway) */
	}''', '''	if (x1 <= x0 || y1 <= y0) {
		return false;                   /* (nothing of it is drawn anyway) */
	}
	if (vcopy_on != 2 && vcopy_by_layer && e->bound[0] != 0) {
		/* lavender (patch_vcmlayer.py): a screen-sized layer boxed by a partial redraw is still the picture */
		GLint lw = 0, lh = 0;

		glActiveTexture(GL_TEXTURE0);
		glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_WIDTH, &lw);
		glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_HEIGHT, &lh);
		glActiveTexture(GL_TEXTURE0 + e->unit);
		if ((int64_t)lw * lh * 16 > (int64_t)view[2] * view[3] ||
		    (int64_t)lw * lh > (int64_t)16 * (x1 - x0) * (y1 - y0)) {
			return false;
		}
	}''')
open(path, 'w', newline='\n').write(s)
print('ok')
