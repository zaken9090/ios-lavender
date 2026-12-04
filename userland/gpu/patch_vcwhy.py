"""lavender: glvcwhy=1 - what is behind a vcm draw that goes over a copy (eagl.c, DIAGNOSTIC only).

User photo 2026-12-01 (lock screen after boot, now and then): the battery icon sits on a black rectangle with
straight edges, half of the icon or all of it. A vcm draw over a copy (patch_vibrantcopy.py) writes its whole
box with blending off, from a copy of what is behind: where that copy is black or empty, the box comes out
black and the icon's other parts are drawn over it. With glvcwhy=1 each such draw reads, before the copy, the
pixel behind the box's centre and its top-left corner (glReadPixels from the target), and when either is dark
(r + g + b < 24) or transparent, says (64 lines at most):
  redwood-gl: vcwhy: frame F, framebuffer FB (canvas C), viewport WxH, box x0,y0 to x1,y1: centre r g b a, corner r g b a
glReadPixels waits for the GPU: for finding the case only.

usage: python patch_vcwhy.py EAGL_C   (after patch_vibrantcopy.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int vcopy_on = 2;                /* boot-arg glvcopy=0 / glvcopy=1 */''', '''static int vcopy_on = 2;                /* boot-arg glvcopy=0 / glvcopy=1 */
static int vcwhy_on;                    /* lavender: boot-arg glvcwhy=1 (patch_vcwhy.py, diagnostic) */
static unsigned vcwhy_said;''')
sub('''	glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)draw);
	glBindFramebuffer(GL_DRAW_FRAMEBUFFER, e->writer);''', '''	glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)draw);
	if (vcwhy_on && vcwhy_said < 64) {
		/* lavender (patch_vcwhy.py): the pixels behind the box, before the copy */
		uint8_t mid[4] = { 0, 0, 0, 0 }, tl[4] = { 0, 0, 0, 0 };

		glReadPixels((x0 + x1) / 2, (y0 + y1) / 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, mid);
		glReadPixels(x0, y1 - 1, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, tl);
		if (mid[0] + mid[1] + mid[2] < 24 || mid[3] == 0 || tl[0] + tl[1] + tl[2] < 24 || tl[3] == 0) {
			vcwhy_said++;
			say("redwood-gl: vcwhy: frame %u, framebuffer %d (canvas %u), viewport %dx%d, box %d,%d to %d,%d: centre %u %u %u %u, "
			    "corner %u %u %u %u''' + NL + '''", e->frames + 1, draw, e->colour, view[2], view[3], x0, y0, x1, y1, mid[0], mid[1], mid[2],
			    mid[3], tl[0], tl[1], tl[2], tl[3]);
		}
	}
	glBindFramebuffer(GL_DRAW_FRAMEBUFFER, e->writer);''')
sub('''		vcopy_on = strstr(arguments, "glvcopy=0") != NULL ? 0 : strstr(arguments, "glvcopy=1") != NULL ? 1 : 2;   /* lavender: patch_vibrantcopy.py */''',
    '''		vcopy_on = strstr(arguments, "glvcopy=0") != NULL ? 0 : strstr(arguments, "glvcopy=1") != NULL ? 1 : 2;   /* lavender: patch_vibrantcopy.py */
		vcwhy_on = strstr(arguments, "glvcwhy=1") != NULL;     /* lavender: patch_vcwhy.py */''')
open(path, 'w', newline=chr(10)).write(s)
print('ok')
