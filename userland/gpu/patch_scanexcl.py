"""lavender: a scanout surface another display surface still names is not drawn into (eagl.c, glscanx=0: off).

User report 2026-12-04: on a side swipe a diagonal line with an artifact flickers. xnu 1258 (LV SCANRACE)
caught the GPU's copy of a finished frame (one full-screen quad: two triangles, the seam the diagonal)
going into a scanout surface the display was holding - 5 times in one boot, surfaces 855/856 while
CoreAnimation's two were 852/858. scan_pick() (patch_scanout.py) takes the next surface the display
does not hold at that moment, but the other display surface of CoreAnimation still carries "lv-show"
with the ID it was given a frame ago: swapped again (or still queued for the panel), it shows that
scanout surface while the new copy is going into it.

Now each display surface's named scanout surface is remembered, and a scanout surface named by another
display surface is passed over (four surfaces, two named at most: one is always free). The once-a-second
line counts the frames for which a surface was passed over this way.

usage: python patch_scanexcl.py EAGL_C   (after patch_scanout.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int scan_last = -1;
static unsigned scan_copies, scan_none;''', '''static int scan_last = -1;
static unsigned scan_copies, scan_none;
static int scan_excl = 1;               /* lavender: boot-arg glscanx=0 - patch_scanexcl.py off */
static struct {
	uint32_t display;                       /* a display surface of CoreAnimation's ... */
	int scan;                               /* ... and the scanout surface it names (-1: none) */
} scan_named[8];
static unsigned scan_passed;

/* lavender (patch_scanexcl.py): `display` names scanout surface `scan` (-1: none) from now on */
static void
scan_remember(uint32_t display, int scan)
{
	int free = -1;

	for (int k = 0; k < 8; k++) {
		if (scan_named[k].display == display) {
			scan_named[k].scan = scan;
			return;
		}
		if (free < 0 && scan_named[k].display == 0) {
			free = k;
		}
	}
	if (free < 0) {
		free = (int)(display % 8);
	}
	scan_named[free].display = display;
	scan_named[free].scan = scan;
}

/* ... true: a display surface other than `display` names scanout surface `scan` */
static bool
scan_named_by_other(uint32_t display, int scan)
{
	for (int k = 0; k < 8; k++) {
		if (scan_named[k].display != 0 && scan_named[k].display != display && scan_named[k].scan == scan) {
			return true;
		}
	}
	return false;
}''')

sub('''		scan_on = strstr(arguments, "glscan=0") == NULL;''', '''		scan_on = strstr(arguments, "glscan=0") == NULL;
		scan_excl = strstr(arguments, "glscanx=0") == NULL;     /* lavender: patch_scanexcl.py */''')

sub('''	for (int n = 1; n <= 4 && pick < 0; n++) {
		int i = (scan_last + n) % 4;

		if (!IOSurfaceIsInUse(scans[i].surface)) {
			pick = i;
		}
	}''', '''	{
		uint32_t me = IOSurfaceGetID(image->surface);
		bool passed = false;

		for (int n = 1; n <= 4 && pick < 0; n++) {
			int i = (scan_last + n) % 4;

			if (scan_excl && scan_named_by_other(me, i)) {
				passed = true;          /* lavender (patch_scanexcl.py): the other surface may show it */
				continue;
			}
			if (!IOSurfaceIsInUse(scans[i].surface)) {
				pick = i;
			}
		}
		scan_passed += passed;
		if (scan_excl) {
			scan_remember(me, pick);
		}
	}''')

sub('''"redwood-gl: %u frames copied to scanout surfaces, %u to their own (all four held)''' + NL + '''", scan_copies, scan_none);''',
    '''"redwood-gl: %u frames copied to scanout surfaces, %u to their own (all four held), %u passed one the other display surface names''' + NL + '''",
			    scan_copies, scan_none, scan_passed);''')
sub('''		scan_copies = scan_none = 0;''', '''		scan_copies = scan_none = scan_passed = 0;''')
open(path, 'w', newline='\n').write(s)
print('ok')
