"""lavender DIAG: zero chroma at the edge of the viewer's turned 1125 x 1497 surfaces, at each lock and unlock (removed afterwards)"""
import sys
p = sys.argv[1] + '/iokit/Kernel/arm/SweetSurface.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''IOReturn
IOSurfaceRootUserClient::trapLock(void *id, void *options, void *seedOut,
''', '''static void
lv_edge(SweetSurface *f, const char *what, unsigned opt)
{
	static uint32_t told;
	if (f->planeCount != 2 || f->width != 1125 || f->height != 1497 || told >= 400) {
		return;
	}
	const struct sweet_surface_plane *c = &f->planes[1];
	const uint8_t *b = (const uint8_t *)f->kernelAddress() + c->offset;
	char who[24], line[200];
	uint32_t all = 0, rows[8] = {}, at = 0;
	for (uint32_t r = 0; r < c->height; r++) {
		for (uint32_t x = 0; x + 1 < f->width; x += 2) {
			if (b[(size_t)r * c->bytesPerRow + x] == 0 && b[(size_t)r * c->bytesPerRow + x + 1] == 0) {
				all++;
				if (x < 16) {
					rows[x / 2]++;
				}
			}
		}
	}
	line[0] = 0;
	for (uint32_t r = 680; r < 692 && r < c->height; r++) {
		const uint8_t *q = b + (size_t)r * c->bytesPerRow;
		at += (uint32_t)snprintf(line + at, sizeof(line) - at, " %02x%02x.%02x%02x", q[0], q[1], q[2], q[3]);
	}
	proc_selfname(who, sizeof(who));
	told++;
	IOLog("LVT3 %s %s opt %#x: surface %u Y %u/%u C %u/%u h %u: zero %u, col 0-7: %u %u %u %u %u %u %u %u |%s\\n", who, what, opt, f->id,
	    f->planes[0].offset, f->planes[0].bytesPerRow, c->offset, c->bytesPerRow, c->height, all, rows[0], rows[1], rows[2], rows[3],
	    rows[4], rows[5], rows[6], rows[7], line);
}

IOReturn
IOSurfaceRootUserClient::trapLock(void *id, void *options, void *seedOut,
''')
sub('''	lv_surface_fresh(s, ((uintptr_t)options & kIOSurfaceLockReadOnly) != 0);       /* lavender: mk_gpuwinval.py */
''', '''	lv_surface_fresh(s, ((uintptr_t)options & kIOSurfaceLockReadOnly) != 0);       /* lavender: mk_gpuwinval.py */
	lv_edge(s, "lock", (unsigned)(uintptr_t)options);
''')
sub('''	if (!((uintptr_t)options & kIOSurfaceLockReadOnly)) {
		lv_surface_written(s); ''', '''	lv_edge(s, "unlock", (unsigned)(uintptr_t)options);
	if (!((uintptr_t)options & kIOSurfaceLockReadOnly)) {
		lv_surface_written(s); ''')
open(p, 'w', newline='\n').write(s)
