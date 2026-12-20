"""lavender: a still of the telephoto's field is exactly the middle half of the back camera's still.

The crop's width was rounded to 16 (992 of 1000) and its height kept (748 of 750), so the telephoto's photo was 0.54 % too wide, and
its middle lay 4 pixels aside and 2 below the wide picture's (which loses the hardware ISP's last 12 rows). iOS looks for a point of the
one picture along the same row of the other: up to 12 rows apart, it found no depth."""
import sys
p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()
def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:90])
    s = s.replace(a, b)
sub('''isp_develop_still(SweetSurface *s, uint64_t raw, const uint32_t g[8], bool rot)
{
	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
''', '''isp_develop_still(SweetSurface *s, uint64_t raw, const uint32_t g0[8], bool rot)
{
	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	uint32_t g[8];
	memcpy(g, g0, sizeof(g));
	if (s_isp_crop2 && yp->width != 0) {    /* lavender (mk_isptelefit.py): the middle half of what the whole picture shows */
		const uint32_t fh = (g[1] - 12) & ~3u;
		const uint32_t fw = MIN((uint32_t)((uint64_t)fh * yp->width / yp->height) & ~1u, g[0]);
		g[6] = (fw / 2) & ~15u;
		g[7] = (uint32_t)((uint64_t)g[6] * yp->height / yp->width) & ~3u;
		g[4] = ((g[0] - g[6]) / 2) & ~1u;
		g[5] = ((fh - g[7]) / 2) & ~1u;
	}
''')
open(p, 'w', newline='\n').write(s)
print('mk_isptelefit: ok')
