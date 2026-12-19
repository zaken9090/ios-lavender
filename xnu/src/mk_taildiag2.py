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
m2s_tail(const char *what, uint32_t n, SweetSurface *f, uint32_t r0, uint32_t rows)
{
	const struct sweet_surface_plane *c = &f->planes[1];
	const uint8_t *b = (const uint8_t *)f->kernelAddress() + c->offset;
	char line[220];
	size_t at = 0;
	line[0] = 0;
	for (uint32_t r = r0; r < r0 + rows && r < c->height; r++) {
		uint32_t z = 0, first = 0, last = 0;
		for (uint32_t x = 0; x + 1 < f->width; x += 2) {
			if (b[(size_t)r * c->bytesPerRow + x] == 0 && b[(size_t)r * c->bytesPerRow + x + 1] == 0) {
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
	static SweetSurface *was;
	static uint32_t left;
	if (was != NULL && left != 0) {
		left--;
		m2s_tail("later", n, was, 552, 10);
	}
''')
sub('''		t_in = t1 - t0;
''', '''		if (d.s->width == 1496 && d.s->height == 1124 && dy >= 992) {
			char w[60];
			snprintf(w, sizeof(w), "at %u,%u %ux%u", dx, dy, dw, dh);
			m2s_tail(w, n, d.s, 552, 10);
			m2s_tail("source", n, s.s, 56, 12);
			if (dx == 1240) {
				OSSafeReleaseNULL(was);
				was = d.s;
				was->retain();
				left = 12;
			}
		}
		t_in = t1 - t0;
''')
# the loops' last word on dh: keep the rectangle's
s = s.replace('''		const bool part = dx != 0 || dy != 0 || dw != d.w || dh != d.h;
''', '''		const bool part = dx != 0 || dy != 0 || dw != d.w || dh != d.h;
''')
open(p, 'w', newline='\n').write(s)
