"""lavender: a surface's first frame goes into its own memory, not into a scanout surface (eagl.c, glscanfirst=0: off).

patch_scanout.py copies a finished display frame into a spare scanout surface and names it in the surface
CoreAnimation swaps; patch_gpuwrote.py does that only for surfaces from the GPU pool, which the kernel gives to
the window server's own one-plane surfaces of 1000 x 2000 and more: the display's two.

The window server also makes snapshots for itself, and one of them is that big: Camera's blurred picture of the
preview at a change of mode out of Video, Slo-mo or Time-lapse, 1125 x 2000 (out of Photo it is 1125 x 1500).
When the pool had 9.5 MB in one piece for it, it was taken for a display frame: its picture went to a scanout
surface that nobody shows, CoreAnimation read the snapshot's own memory, zeroes, and the whole fade of the
switch was black. Whether the pool has the room depends on what else lives there (the lazy textures of
patch_packedlazy.py left more: black at most switches; before, at some. Run q22e53 with glsnaplog=1: the two
snapshots without a copy into their memory are the two black ones, the third has both).

The display's surfaces are drawn frame after frame, a snapshot once. Now the first frame drawn into a surface is
copied into its own memory, as for a surface that is not from the pool; scanout surfaces are used from its second
frame on. The last eight surfaces are remembered, the longest unused forgotten first. For the display that is one
frame after boot shown from its own surface, as when all four scanout surfaces are held.

usage: python patch_scanfirst.py EAGL_C   (after patch_packedlazy.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new.replace('@NL@', NL))


sub('''static GLuint
scan_pick(struct eagl *e, struct image *image)
{''', '''static int scan_first = 1;               /* lavender: boot-arg glscanfirst=0 (patch_scanfirst.py) */

/* lavender (patch_scanfirst.py): has a frame been drawn into this surface before? (and now one has) */
static bool
scan_seen(IOSurfaceRef surface)
{
	static uint32_t ids[8];
	static uint64_t used[8];
	static unsigned told;
	uint32_t id = IOSurfaceGetID(surface);
	uint64_t now = now_us();
	int old = 0;

	for (int i = 0; i < 8; i++) {
		if (ids[i] == id) {
			used[i] = now;
			return true;
		}
		if (used[i] < used[old]) {
			old = i;
		}
	}
	ids[old] = id;
	used[old] = now;
	if (told++ < 16) {
		say("redwood-gl: the first frame into IOSurface %u goes into its own memory (a snapshot is drawn once and read "
		    "there)@NL@", id);
	}
	return false;
}

static GLuint
scan_pick(struct eagl *e, struct image *image)
{''')

sub('''	if (!scan_on || image->surface == NULL || image->width < 800 || image->height < 1700 || !lv_pool_surface(image->surface)) {
		return 0;
	}
	for (int i = 0; i < 4; i++) {''', '''	if (!scan_on || image->surface == NULL || image->width < 800 || image->height < 1700 || !lv_pool_surface(image->surface)) {
		return 0;
	}
	if (scan_first && !scan_seen(image->surface)) {
		scan_name(image->surface, 0);           /* lavender: patch_scanfirst.py */
		return 0;
	}
	for (int i = 0; i < 4; i++) {''')

sub('''		scan_on = strstr(arguments, "glscan=0") == NULL;''', '''		scan_on = strstr(arguments, "glscan=0") == NULL;
		scan_first = strstr(arguments, "glscanfirst=0") == NULL;        /* lavender: patch_scanfirst.py */''')

open(path, 'w', newline='').write(s)
print('patch_scanfirst: ok')
