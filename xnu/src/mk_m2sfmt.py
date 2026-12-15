"""lavender DIAG: the M2S scaler names the surfaces it turns down (patch 1459, to be removed).

The camera's Video / Slo-mo preview stops after a few seconds: mediaserverd's "Preview Scaler" rotates the
1920x1080 '420v' frames into 1080x1920 'p420' surfaces and every transfer fails (-12219). This prints the first
lv_m2s_bad (default 8) refused requests with both surfaces' format, planes and sizes.

usage: python mk_m2sfmt.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(path, newline='').read()
old = '''	    (s.kind != M2_BGRA && s.s->planeCount < 2) || (d.kind != M2_BGRA && d.s->planeCount < 2)) {
		r = kIOReturnUnsupported;
		goto out;
	}'''
new = '''	    (s.kind != M2_BGRA && s.s->planeCount < 2) || (d.kind != M2_BGRA && d.s->planeCount < 2)) {
		r = kIOReturnUnsupported;
		static uint32_t bad, badmax = 0xffffffffu;
		if (badmax == 0xffffffffu) {
			badmax = 8;
			PE_parse_boot_argn("lv_m2s_bad", &badmax, sizeof(badmax));
		}
		if (bad++ < badmax) {
			for (int k = 0; k < 2; k++) {
				SweetSurface *q = k == 0 ? s.s : d.s;
				LOG("refused (%s): %s surface %u %ux%u fmt 0x%08x bpe %u bpr %u alloc %u planes %u", who,
				    k == 0 ? "source" : "destination", q->id, q->width, q->height, q->pixelFormat, q->bytesPerElement,
				    q->bytesPerRow, q->allocSize, q->planeCount);
				for (uint32_t p = 0; p < q->planeCount && p < 4; p++) {
					const struct sweet_surface_plane *pl = &q->planes[p];
					LOG("  plane %u: %ux%u bpr %u offset %u size %u bpe %u element %ux%u", p, pl->width, pl->height,
					    pl->bytesPerRow, pl->offset, pl->size, pl->bytesPerElement, pl->elementWidth, pl->elementHeight);
				}
			}
		}
		goto out;
	}'''
assert s.count(old) == 1
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('mk_m2sfmt: ok')
