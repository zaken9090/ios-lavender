"""lavender: boot-arg glsnaplog=1 logs every surface CoreAnimation attaches and every target copied to memory - eagl.c.

Diagnostic for the poster gallery's black previews (docs/METAL-PLAN.md, 2026-12-03): the render server takes the
snapshots of the posters' scenes; this shows which surfaces it draws them into and whether their memory gets the
picture (target_to_surface). Off by default; the attach log otherwise stops after 24 lines.

usage: python patch_snaplog.py EAGL_C   (run by .github/workflows/userland.yml, after patch_sumevery.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static unsigned sum_every = 30;         /* lavender: boot-arg glsumevery=N (patch_sumevery.py): frames between sums */
''', '''static unsigned sum_every = 30;         /* lavender: boot-arg glsumevery=N (patch_sumevery.py): frames between sums */
static int snap_log;                    /* lavender: boot-arg glsnaplog=1 (patch_snaplog.py, diagnostic) */
''')
sub('''		if ((argument = strstr(arguments, "glsumevery=")) != NULL) {     /* lavender: patch_sumevery.py */
''', '''		snap_log = strstr(arguments, "glsnaplog=1") != NULL;            /* lavender: patch_snaplog.py */
		if ((argument = strstr(arguments, "glsumevery=")) != NULL) {     /* lavender: patch_sumevery.py */
''')
sub('''	image->drawn = false;
	if (image->mirror != 0) {
		GLint read = 0, draw = 0;
''', '''	image->drawn = false;
	if (snap_log) {
		static unsigned told;

		if (told++ < 400) {
			say("redwood-gl: snap: target IOSurface %u (%d x %d) to its memory%s\\n", IOSurfaceGetID(surface),
			    image->width, image->height, image->mirror != 0 ? " (GPU copy)" : " (read back)");
		}
	}
	if (image->mirror != 0) {
		GLint read = 0, draw = 0;
''')
sub('''	if (attached++ < 24) {
		say("redwood-gl: -attachImage: texture %d is IOSurface %u''', '''	if (attached++ < 24 || snap_log) {
		say("redwood-gl: -attachImage: texture %d is IOSurface %u''')
open(path, 'w', newline='\n').write(s)
print('ok')
