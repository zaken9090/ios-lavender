r"""lavender: a group's plates also under the blur whose radius varies (eagl.c).

Seen by the user (2026-12-10): in the App Library, when the page is moved up, the tiles "hide behind an
invisible edge" while their icons go on. Screenshots with the finger held (run al1210a): every tile's plate is
cut along one line about a hundred pixels under the search field; above it only the icons are drawn, blurred.

While the page moves CoreAnimation draws it into one group and lays that group in two parts: the page itself
with "img"/"cim", and the strip under the search field with "vrb" (function 39), the blur whose radius varies
(eagl's vblur_draw_begin()). patch_groupside.py keeps the tiles' plates beside the group and puts them under
the group only at an "img"/"cim" lay - the strip got none.

Now a "vrb" draw that reads such a group gets the plates first as well: the same draw with our program over a
copy of what is behind (CoreAnimation's matrix for draws with no program, texture coordinates in pixels), then
CoreAnimation's own draw. The plates in the strip are not blurred (the icons are): their edges stay sharp for
those hundred pixels.

Boot-arg glsidevrb=0: as before.

usage: python patch_sidevrb.py EAGL_C   (after patch_sidefree.py in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int gside_on = 1;                /* boot-arg glgroupside=0 */
''', '''static int gside_on = 1;                /* boot-arg glgroupside=0 */
static int gside_vrb_on = 1;            /* boot-arg glsidevrb=0 (patch_sidevrb.py) */
''')
sub('''	} else if (e->program != 0 && e->bound[0] != 0 && e->bound[0] != e->colour && (from = group_of(e, e->bound[0])) != NULL &&
	    from->state == GROUP_SIDE && from->side != 0) {
		/* a group with a side drawn onto something: its plates first */
		if (!(function == 1 || function == 3) || !group_uniform(e, "vertex_matrix", matrix) || !gside_programs(e)) {
''', '''	} else if ((e->program != 0 || (gside_vrb_on && function == FUNCTION_VARIABLE_BLUR)) && e->bound[0] != 0 &&
	    e->bound[0] != e->colour && (from = group_of(e, e->bound[0])) != NULL &&
	    from->state == GROUP_SIDE && from->side != 0) {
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
