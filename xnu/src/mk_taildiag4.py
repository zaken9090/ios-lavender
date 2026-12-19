"""lavender DIAG: zero chroma in the last rows of the viewer's 1496 x 1124 surfaces after each transfer (removed afterwards)"""
import sys
p = sys.argv[1] + '/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''static IOReturn
m2s_transfer(const uint8_t *rq, const char *who, uint32_t n)
{
''', '''/* zero pairs of rows r0.. of plane 1, per row: count (first-last byte) */
static void
m2s_tail(const char *what, uint32_t n, SweetSurface *f, uint32_t r0, uint32_t rows, const uint8_t *va)
{
	const struct sweet_surface_plane *c = &f->planes[1];
	const uint8_t *b = va + c->offset;
	char line[220];
	size_t at = 0;
	line[0] = 0;
	for (uint32_t r = r0; r < r0 + rows && r < c->height; r++) {
		uint32_t z = 0, first = 0, last = 0;
		for (uint32_t x = 0; x + 1 < f->width; x += 2) {
			if (b[(size_t)r * c->bytesPerRow + x] < 60 && b[(size_t)r * c->bytesPerRow + x + 1] < 60) {
				first = z++ == 0 ? x : first;
				last = x;
			}
		}
		if (z != 0 && at < sizeof(line) - 32) {
			at += (size_t)snprintf(line + at, sizeof(line) - at, " %u:%u(%u-%u)", r, z, first, last);
		}
	}
	IOLog("LVT2 %u %s: surface %u bpr %u off %u size %u wrapped %d:%s\\n", n, what, f->id, c->bytesPerRow, c->offset, f->allocSize,
	    f->wrapped, line);
}

static IOReturn
m2s_transfer(const uint8_t *rq, const char *who, uint32_t n)
{
''')
sub('''		if (fast != 0 && cva == NULL) {         /* (mk_m2sfast.py) read through this mapping: flushed */
''', '''		const bool dg = s.s->width == 1440 && s.s->height == 1080 && strcmp(who, "backboardd") == 0;
		if (dg && cva != NULL) {
			extern bool topaz_surface_drawn(SweetSurface *surface, uint64_t milliseconds);
			m2s_tail("source before", n, s.s, 532, 10, cva);
			for (uint32_t r = 534; r < 544; r++) {
				const uint8_t *q = cva + s.s->planes[1].offset + (size_t)r * s.s->planes[1].bytesPerRow;
				IOLog("LVT4 %u row %u: at 1296 %02x%02x 1312 %02x%02x 1344 %02x%02x 1400 %02x%02x 1420 %02x%02x 1422 %02x%02x 1424 %02x%02x 1436 %02x%02x\\n", n, r, q[1296],
				    q[1297], q[1312], q[1313], q[1344], q[1345], q[1400], q[1401], q[1420], q[1421], q[1422], q[1423], q[1424], q[1425], q[1436], q[1437]);
			}
			const bool dr = topaz_surface_drawn(s.s, 0);
			IOSleep(5);
			m2s_tail(dr ? "drawn, cached +5 ms" : "NOT DRAWN, cached +5 ms", n, s.s, 532, 10, cva);
			m2s_tail("memory +5 ms", n, s.s, 532, 10, (const uint8_t *)s.s->kernelAddress());
		}
		if (fast != 0 && cva == NULL) {         /* (mk_m2sfast.py) read through this mapping: flushed */
''')
sub('''		t_in = t1 - t0;
''', '''		if (dg && d.s->planeCount == 2) {
			m2s_tail("made", n, d.s, 640, 80, d.va);
		}
		t_in = t1 - t0;
''')
open(p, 'w', newline='\n').write(s)
