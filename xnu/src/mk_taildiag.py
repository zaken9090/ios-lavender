"""lavender DIAG: zero chroma in the last rows, at three places (removed afterwards)"""
import sys
d = sys.argv[1] + '/iokit/Kernel/arm/'


def patch(f, pairs):
    s = open(d + f, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(d + f, 'w', newline='\n').write(s)


patch('LavenderIsp.cpp', [('''/* the CPP's buffers: at the first frame, while the pool has room */
static void
isp_cpp_bufs(void)
''', '''extern "C" void lv_tail(const char *who, const uint8_t *uv, uint32_t bpr, uint32_t w, uint32_t rows);
extern "C" void
lv_tail(const char *who, const uint8_t *uv, uint32_t bpr, uint32_t w, uint32_t rows)
{
	char line[200];
	size_t at = 0;
	uint32_t all = 0;
	line[0] = 0;
	for (uint32_t r = rows > 12 ? rows - 12 : 0; r < rows; r++) {
		const uint8_t *c = uv + (size_t)r * bpr;
		uint32_t n = 0, first = 0, last = 0;
		for (uint32_t x = 0; x + 1 < w; x += 2) {
			if (c[x] < 40 && c[x + 1] < 40) {
				first = n++ == 0 ? x : first;
				last = x;
			}
		}
		all += n;
		if (n != 0 && at < sizeof(line) - 30) {
			at += (size_t)snprintf(line + at, sizeof(line) - at, " %u:%u(%u-%u)", r, n, first, last);
		}
	}
	IOLog("LVTAIL %s: %ux%u: %u%s\\n", who, w, rows, all, line);
}

/* the CPP's buffers: at the first frame, while the pool has room */
static void
isp_cpp_bufs(void)
'''), ('''	const bool fit = lv_neon_fit(p, p + n, va + yp->offset, va + cp->offset, g);
	absolutetime''', '''	const bool fit = lv_neon_fit(p, p + n, va + yp->offset, va + cp->offset, g);
	lv_tail("cpp in", s_cpp_va[0] + n, w, w, h / 2);
	lv_tail("cpp out", p + n, w, w, h / 2);
	lv_tail("isp surface", va + cp->offset, cp->bytesPerRow, W, H / 2);
	absolutetime''')])
patch('LavenderAve.cpp', [('''	if (sw - tx >= fW && sh - ty >= fH && ty / 2 + (fH + 1) / 2 <= sch) {
''', '''	if (sh > 1600 && tx == 0) {
		char t[40];
		snprintf(t, sizeof(t), "ave %u cached at %u", id, ty);
		::lv_tail(t, base + p1->offset, p1->bytesPerRow, sw, sch);
		snprintf(t, sizeof(t), "ave %u memory at %u", id, ty);
		::lv_tail(t, (const uint8_t *)in->kernelAddress() + p1->offset, p1->bytesPerRow, sw, sch);
	}
	if (sw == 512 && sh == 512) {
		const uint8_t *c = base + p1->offset, *l = base + p0->offset;
		char t[60];
		for (int k = 0; k < 2; k++) {
			snprintf(t, sizeof(t), "tile %u frame %u %s", id, fno, k != 0 ? "memory" : "view");
			::lv_tail(t, c, p1->bytesPerRow, sw, 136);
			IOLog("LVTAIL %s: bpr %u %u at %u %u, rows Y/C at col 400:", t, p0->bytesPerRow, p1->bytesPerRow, p0->offset, p1->offset);
			for (uint32_t r = 124; r < 142; r++) {
				IOLog(" %02x/%02x%02x", l[(size_t)r * 2 * p0->bytesPerRow + 400], c[(size_t)r * p1->bytesPerRow + 400],
				    c[(size_t)r * p1->bytesPerRow + 401]);
			}
			IOLog("\\n");
			sweet_dcache_flush((vm_offset_t)base, in->allocSize);
		}
	}
	if (sw - tx >= fW && sh - ty >= fH && ty / 2 + (fH + 1) / 2 <= sch) {
'''), ('''static const uint8_t *
ave_view(SweetSurface *s, const char **how)
''', '''extern "C" void lv_tail(const char *who, const uint8_t *uv, uint32_t bpr, uint32_t w, uint32_t rows);
static const uint8_t *
ave_view(SweetSurface *s, const char **how)
''')])
