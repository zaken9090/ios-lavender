"""lavender: is the home-swipe diagonal in the frame's memory? (eagl.c, boot-arg glseam=1; diagnostics)

User report + slow video 2026-12-05: at the start of a side swipe on the home screen a dotted line runs along
the diagonal of the home wallpaper's quad (-185.5,-186.25 to 1310.5,2622.25: slope 1.877), 3-4 frames.
FD_A5XX_UBWC=0 removes it; screenshots come too late to see it. With glseam=1, after each copy of a frame into
its scanout surface the GPU is waited for and the surface read along that diagonal (both ways up): a point is
"off" when a colour channel differs from both neighbours 4 rows above and below by more than 12 while those
two agree within 6. A frame with 6 or more off points is written down.

usage: python patch_seamcheck.py EAGL_C   (after patch_scantri.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int scan_tri = 1;                /* lavender: boot-arg glscantri=0 - patch_scantri.py off */''',
    '''static int scan_tri = 1;                /* lavender: boot-arg glscantri=0 - patch_scantri.py off */
static int seam_check;                  /* lavender: boot-arg glseam=1 (patch_seamcheck.py, diagnostic) */''')
sub('''		scan_tri = strstr(arguments, "glscantri=0") == NULL;    /* lavender: patch_scantri.py */''',
    '''		scan_tri = strstr(arguments, "glscantri=0") == NULL;    /* lavender: patch_scantri.py */
		seam_check = strstr(arguments, "glseam=1") != NULL;     /* lavender: patch_seamcheck.py */''')

sub('''static void
target_to_surface(struct eagl *e, struct image *image)
{''', r'''/* lavender (patch_seamcheck.py): the points along the wallpaper quad's diagonal that differ from their neighbours */
static void
seam_look(struct eagl *e, IOSurfaceRef surface, int width, int height)
{
	static unsigned frames, seen, said, most;
	static uint64_t since;
	const uint8_t *mem;
	size_t row;
	unsigned off[2] = { 0, 0 }, points = 0;

	glFinish();
	if (IOSurfaceLock(surface, kIOSurfaceLockReadOnly, NULL) != 0) {
		return;
	}
	mem = IOSurfaceGetBaseAddress(surface);
	row = IOSurfaceGetBytesPerRow(surface);
	for (int x = 200; x < width - 100 && mem != NULL; x += 3) {
		int y0 = (int)(-186.25 + (x + 185.5) * 1.877 + 0.5);

		for (int up = 0; up < 2; up++) {
			bool bad = false;

			points += up == 0;
			for (int d = -4; d <= 4 && !bad; d++) {     /* (the seam may be a pixel or three off the line worked out) */
				int y = (up ? height - 1 - y0 : y0) + d;
				const uint8_t *p, *a, *b;

				if (y < 10 || y >= height - 10) {
					continue;
				}
				p = mem + (size_t)y * row + (size_t)x * 4;
				a = p - 8 * row;
				b = p + 8 * row;
				for (int c = 0; c < 3; c++) {
					int da = p[c] - a[c], db = p[c] - b[c], ab = a[c] - b[c];

					if ((da > 10 || da < -10) && (db > 10 || db < -10) && (da > 0) == (db > 0) && ab <= 6 && ab >= -6) {
						bad = true;
					}
				}
			}
			off[up] += bad;
		}
	}
	IOSurfaceUnlock(surface, kIOSurfaceLockReadOnly, NULL);
	frames++;
	most = off[0] > most ? off[0] : off[1] > most ? off[1] : most;
	if (off[0] >= 4 || off[1] >= 4) {
		seen++;
		if (said++ < 200) {
			say("redwood-gl: seam: frame %u, surface %u: %u of %u points off the diagonal (%u upside down)''' + NL + r'''",
			    e->frames + 1, IOSurfaceGetID(surface), off[0], points, off[1]);
		}
	}
	if (now_us() - since >= 10000000) {
		if (since != 0) {
			say("redwood-gl: seam: %u of %u frames in 10 s with a dotted diagonal; most points off in one: %u''' + NL + r'''", seen, frames, most);
		}
		since = now_us();
		frames = seen = most = 0;
	}
}

static void
target_to_surface(struct eagl *e, struct image *image)
{''')

sub('''		if (scan_detach) {
			/* lavender (patch_scandetach.py): nothing of ours names the surface after its copy */''',
    '''		if (seam_check && scan_last >= 0 && scans[scan_last].surface != NULL && image->width >= 1000) {
			seam_look(e, scans[scan_last].surface, image->width, image->height);   /* lavender: patch_seamcheck.py */
		}
		if (scan_detach) {
			/* lavender (patch_scandetach.py): nothing of ours names the surface after its copy */''')
open(path, 'w', newline='\n').write(s)
print('ok')
