"""lavender: count GPU submissions that name a full-screen surface while the display holds it (patch 1258, diagnostics).

User report 2026-12-04: on a side swipe a diagonal line with an artifact flickers. The finished frame
is copied by the GPU (one full-screen quad of two triangles, u_blitter) into a scanout surface
(patch_scanout.py); a copy landing in a surface the panel is showing would be seen half done, the
seam of the two triangles being the diagonal. Here every submission that names a GPU-pool surface of
at least 1000x2000 whose use count (the display's hold, offset 0x18 of the state page) is not 0 is
counted: the first 20 are logged one by one, then a line every 200.

boot-arg lv_scanrace=0: off (default 1 while this is being looked into).

usage: python mk_scanrace.py XNU_TREE   (after mk_lvkill.py)
"""
import sys

tree = sys.argv[1]
NL = chr(92) + 'n'


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


patch(f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp', '''			if (b->surface != NULL) {
				b->surface->drawn = request->fence;
			}''', '''			if (b->surface != NULL) {
				b->surface->drawn = request->fence;
				/* lavender (mk_scanrace.py): a full-screen surface the display holds is named again */
				SweetSurface * rs = b->surface;
				if (gScanRace && rs->gpuPool && rs->width >= 1000 && rs->height >= 2000 && rs->state != NULL) {
					int64_t use = *(volatile int64_t *)((uint8_t *)rs->state->getBytesNoCopy() + 0x18);
					if (use > 0 && (++gScanRaced <= 20 || (gScanRaced % 200) == 0)) {
						IOLog("LV SCANRACE %u: submission %u names surface %u (%ux%u) held %lld times by the display''' + NL + '''",
						    gScanRaced, request->fence, rs->id, rs->width, rs->height, use);
					}
				}
			}''')
patch(f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp', '''/* the display waits for the GPU to be done drawing a surface before it shows it */''',
    '''/* lavender (mk_scanrace.py): boot-arg lv_scanrace=0 - no count of submissions naming a surface on display */
static TUNABLE(uint32_t, gScanRace, "lv_scanrace", 1);
static uint32_t gScanRaced;

/* the display waits for the GPU to be done drawing a surface before it shows it */''')
print('ok')
