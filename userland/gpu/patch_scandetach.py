"""lavender: a scanout surface is let go of by our framebuffer right after the frame is copied into it (eagl.c, glscandet=0: off).

User report 2026-12-04: a diagonal line with an artifact flickers on side swipes. xnu 1259/1260 count GPU
submissions naming a scanout surface the panel shows, held by the display, 1-2 per backboardd life, though
scan_pick() passes over the surfaces IOSurfaceIsInUse() calls in use (patch_scaninuse.py: it sees the holds).
target_to_surface() left the scanout surface attached to e->writer after the copy, so the context's
framebuffer state kept naming it until something else was drawn: a later submission (a flush, a resolve of
that framebuffer) names, and may write, the surface the panel shows by then. Now it is detached at once,
with the frame's texture from e->reader.

usage: python patch_scandetach.py EAGL_C   (after patch_scaninuse.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int scan_excl = 1;               /* lavender: boot-arg glscanx=0 - patch_scanexcl.py off */''',
    '''static int scan_excl = 1;               /* lavender: boot-arg glscanx=0 - patch_scanexcl.py off */
static int scan_detach = 1;             /* lavender: boot-arg glscandet=0 - patch_scandetach.py off */''')
sub('''		scan_excl = strstr(arguments, "glscanx=0") == NULL;     /* lavender: patch_scanexcl.py */''',
    '''		scan_excl = strstr(arguments, "glscanx=0") == NULL;     /* lavender: patch_scanexcl.py */
		scan_detach = strstr(arguments, "glscandet=0") == NULL; /* lavender: patch_scandetach.py */''')
sub('''			if (boxed) {
				glEnable(GL_SCISSOR_TEST);
			}
		}
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
		if (snap_log''', '''			if (boxed) {
				glEnable(GL_SCISSOR_TEST);
			}
		}
		if (scan_detach) {
			/* lavender (patch_scandetach.py): nothing of ours names the surface after its copy */
			glFramebufferTexture2D(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, 0, 0);
			glFramebufferTexture2D(GL_READ_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, 0, 0);
		}
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
		if (snap_log''')
open(path, 'w', newline='\n').write(s)
print('ok')
