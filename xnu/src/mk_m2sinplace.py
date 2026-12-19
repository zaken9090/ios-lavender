"""lavender: the M2 scaler writes into an ordinary surface in place, and nothing outside its rectangle.

The destination was copied to a buffer, the rectangle drawn there and the whole surface copied back. The photo viewer puts a picture
together from HEIC tiles in several threads: most through the scaler, the narrow ones at the edge by the CPU. What the CPU wrote
between the two copies was lost: a green line (zero chroma) at the edge of most front photos in the viewer. The files were right.

The buffer is there for the display's and the GPU pool's surfaces, whose kernel view is slow to read. An ordinary surface's kernel view
is cached like the program's own: it needs no copy at all. Where the buffer stays, a partial rectangle goes back row by row.

boot-arg: lv_m2s_inplace=0: through the buffer, whole surfaces back, as before.

usage: python mk_m2sinplace.py XNU_TREE (after mk_surfplanes.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''static IOReturn
m2s_transfer(const uint8_t *rq, const char *who, uint32_t n)
{
''', '''/* lavender (mk_m2sinplace.py): the rectangle of the picture b back into the surface at a */
static void
m2s_rect_back(const struct m2pic *d, uint8_t *a, const uint8_t *b, uint32_t dx, uint32_t dy, uint32_t dw, uint32_t dh)
{
	const uint32_t planes = d->kind == M2_BGRA ? 1 : 2;
	for (uint32_t k = 0; k < planes; k++) {
		const uint32_t bpr = d->s->planeCount ? d->s->planes[k].bytesPerRow : d->s->bytesPerRow;
		const uint32_t off = d->s->planeCount ? d->s->planes[k].offset : d->s->offset;
		const bool half = k == 1 && d->kind == M2_YUV420;
		uint32_t x = d->kind == M2_BGRA ? dx * 4 : dx, n = d->kind == M2_BGRA ? dw * 4 : dw, y0 = dy, y1 = dy + dh;
		if (k == 1) {                           /* whole pairs */
			n = ((x + n + 1) & ~1u) - (x & ~1u);
			x &= ~1u;
		}
		if (half) {
			y0 = (dy + 1) / 2;              /* (the rows the loops write: those of even luma rows) */
			y1 = (dy + dh + 1) / 2;
			y1 = y1 < d->s->planes[1].height ? y1 : d->s->planes[1].height;
		}
		for (uint32_t y = y0; y < y1; y++) {
			memcpy(a + off + (uint64_t)y * bpr + x, b + off + (uint64_t)y * bpr + x, n);
		}
	}
}

static IOReturn
m2s_transfer(const uint8_t *rq, const char *who, uint32_t n)
{
''')
sub('''		if (s.s->gpuPool && s.s->scanoutPhys != 0 && s.s->memory != NULL && s.s->memory->getLength() < (1ull << 31)) {
			cva =''', '''		static int inplace = -1;                /* (mk_m2sinplace.py) */
		if (inplace < 0) {
			inplace = 1;
			PE_parse_boot_argn("lv_m2s_inplace", &inplace, sizeof(inplace));
		}
		const bool part = dx != 0 || dy != 0 || dw != d.w || dh != d.h;
		if (inplace != 0 && fast != 0 && pk == NULL && !d.s->gpuPool && d.s->scanoutPhys == 0 && !d.s->wrapped && d.s != s.s) {
			db = d.va;
			din = true;
		}
		if (s.s->gpuPool && s.s->scanoutPhys != 0 && s.s->memory != NULL && s.s->memory->getLength() < (1ull << 31)) {
			cva =''')
sub('''		if (d.va != dva) {
			memcpy(dva, d.va, d.s->allocSize);
			d.va = dva;
''', '''		if (d.va != dva) {
			if (inplace != 0 && part && pk == NULL) {
				m2s_rect_back(&d, dva, d.va, dx, dy, dw, dh);
			} else {
				memcpy(dva, d.va, d.s->allocSize);
			}
			d.va = dva;
''')
open(p, 'w', newline='\n').write(s)
