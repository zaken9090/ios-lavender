"""lavender: a packed camera picture is never shown as itself (patch 1591).

The preview of Video, Slo-mo and Time-lapse comes as packed 10-bit surfaces; the display shows the scaler's 8-bit
picture each of them names (mk_m2sring.py). When that picture was given back before the surface had its swap, the
surface named nothing and the display showed the packed memory itself: one frame of stripes over the whole
preview, at most mode switches and now and then inside Video and Slo-mo. Two ways led there:
  - no room in the GPU pool for one more picture of the ring (Video keeps the pool full): every picture the
    display did not hold was given back, those still waiting for their swap too;
  - the first pictures of a mode with another size replace the ring's old ones while the last surfaces of the
    mode before are still on their way to the panel.

Now, with no room, the ring takes the picture that has waited longest when there is one, and gives pictures back
only when there is none. And a packed surface that names nothing is shown as the last 8-bit picture that was
shown when that still fits (the same picture once more), else its layer is left out of that swap (black).
lv_fb_nopacked=0: as before. A line counts both ("SWEET FB: packed camera pictures without their 8-bit picture").

usage: python mk_nopacked.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, subs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (rel, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''		if (pa == 0) {
			/* (mk_ringfree.py) the ring's pictures that the display does not hold go back first */
''', '''		/* (mk_nopacked.py) not when one that waits can be taken: giving them back leaves their surfaces bare */
		if (pa == 0 && !(waits >= 0 && s_ring[waits] != NULL && s_ring[waits]->width == w && s_ring[waits]->height == h &&
		    s_ring[waits]->pixelFormat == fmt)) {
			/* (mk_ringfree.py) the ring's pictures that the display does not hold go back first */
'''),
])

patch('iokit/Kernel/arm/SweetFramebuffer.cpp', [
    ('''				memcpy(&shownRec[0x54 + 4 * i], &other, sizeof(other));
				changed = true;
				lv_m2s_swapped(z);              /* (mk_ringwait.py) the ring's picture has its swap */
''', '''				memcpy(&shownRec[0x54 + 4 * i], &other, sizeof(other));
				changed = true;
				lv_m2s_swapped(z);              /* (mk_ringwait.py) the ring's picture has its swap */
				lv_last_twin = other;           /* (mk_nopacked.py) */
'''),
    ('''				/* (mk_ringwait.py) a packed camera surface without its 8-bit picture: counted */
				static uint32_t self, said;
				self++;
				if (self - said >= 30 || said == 0) {
					IOLog("SWEET FB: %u packed camera pictures shown as themselves (surface %u names %u)\\n", self, sid, other);
					said = self;
				}
''', '''				/*
				 * (mk_ringwait.py) a packed camera surface without its 8-bit picture: counted;
				 * (mk_nopacked.py) and not shown as it is: the last picture once more, or no camera layer
				 */
				static uint32_t self, said, again;
				static int nopacked = -1;
				if (nopacked < 0) {
					nopacked = 1;
					PE_parse_boot_argn("lv_fb_nopacked", &nopacked, sizeof(nopacked));
				}
				self++;
				if (nopacked != 0) {
					SweetSurface *q = lv_last_twin != 0 ? sweet_surface_copy(lv_last_twin) : NULL;
					uint32_t put = 0;
					if (q != NULL && q->gpuPool && q->width == s->width && q->height == s->height) {
						put = lv_last_twin;
						again++;
					} else {
						uint32_t mask = get32(shownRec, 0x104) & ~(1u << i);
						memcpy(&shownRec[0x104], &mask, sizeof(mask));
					}
					memcpy(&shownRec[0x54 + 4 * i], &put, sizeof(put));
					changed = true;
					OSSafeReleaseNULL(q);
				}
				if (self - said >= 30 || said == 0) {
					IOLog("SWEET FB: %u packed camera pictures without their 8-bit picture (surface %u): %u shown as the last "
					    "one, %u left out\\n", self, sid, again, nopacked != 0 ? self - again : 0);
					said = self;
				}
'''),
    ('''extern "C" void lv_m2s_swapped(SweetSurface *s);        /* LavenderM2Scaler.cpp (mk_ringwait.py) */
''', '''extern "C" void lv_m2s_swapped(SweetSurface *s);        /* LavenderM2Scaler.cpp (mk_ringwait.py) */
static uint32_t lv_last_twin;                           /* (mk_nopacked.py) the last 8-bit picture shown for a packed one */
'''),
])
print('ok')
