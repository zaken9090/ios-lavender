"""lavender: LV SCANRACE says whether the surface is on the panel or only queued for it (patch 1259, diagnostics).

xnu 1258 counts GPU submissions naming a full-screen surface the display holds - but a hold is also
taken for a frame still queued for the presenter, which the display waits for anyway (no tear). Now
the line says where the MDP's VIG0 fetches from: "on the panel" (the address scanFrom() set last),
"just replaced" (the one before: on the panel until the next vsync latches the new one) or "queued".
A separate count of the first two is the number of real tears.

usage: python mk_scanrace2.py XNU_TREE   (after mk_scanrace.py)
"""
import sys

tree = sys.argv[1]
NL = chr(92) + 'n'


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


fb = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
patch(fb, '''static AppleCLCD *sweet_cons_fb;''', '''static AppleCLCD *sweet_cons_fb;
uint64_t sweet_fb_scan_now, sweet_fb_scan_prev;        /* lavender (mk_scanrace2.py): VIG0's fetch address, last and before */''')
patch(fb, '''	fScanPhys = pa;
	fScanStride = stride;
}''', '''	if (pa != fScanPhys) {
		sweet_fb_scan_prev = fScanPhys;         /* lavender: mk_scanrace2.py */
	}
	sweet_fb_scan_now = pa;
	fScanPhys = pa;
	fScanStride = stride;
}''')

gpu = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(gpu, '''static uint32_t gScanRaced;''', '''static uint32_t gScanRaced, gScanOnPanel;
extern uint64_t sweet_fb_scan_now, sweet_fb_scan_prev;  /* SweetFramebuffer.cpp (mk_scanrace2.py) */''')
patch(gpu, '''					if (use > 0 && (++gScanRaced <= 20 || (gScanRaced % 200) == 0)) {
						IOLog("LV SCANRACE %u: submission %u names surface %u (%ux%u) held %lld times by the display''' + NL + '''",
						    gScanRaced, request->fence, rs->id, rs->width, rs->height, use);
					}''', '''					uint64_t lo = rs->scanoutPhys + rs->offset, hi = lo + (uint64_t)rs->height * rs->bytesPerRow;
					int where = rs->scanoutPhys == 0 ? 0 : (sweet_fb_scan_now >= lo && sweet_fb_scan_now < hi) ? 2 :
					    (sweet_fb_scan_prev >= lo && sweet_fb_scan_prev < hi) ? 1 : 0;
					if (use > 0) {
						gScanOnPanel += where != 0;
					}
					if (use > 0 && (++gScanRaced <= 40 || (gScanRaced % 200) == 0)) {
						static const char * const wheres[] = { "queued", "just replaced", "on the panel" };
						IOLog("LV SCANRACE %u: submission %u names surface %u (%ux%u) held %lld times by the display, %s (%u on the panel so far)''' + NL + '''",
						    gScanRaced, request->fence, rs->id, rs->width, rs->height, use, wheres[where], gScanOnPanel);
					}''')
print('ok')
