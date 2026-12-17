"""lavender: a video played upright is composed by the display, not by the CPU (patch 1489).

An upright movie in Photos: backboardd has the M2 scaler turn every decoded frame into a 1080x1920 4:2:0 surface of its own
and gives it to the display as the layer under the UI. The MDP composes such a pair by itself when both are in the GPU pool
(mk_fbyuv.py), but the pool took 4:2:0 surfaces of mediaserverd only, so each of these frames was composed by the CPU: 45 ms,
about 14 frames a second, the video and then the UI over it drawn into the buffer on the panel. A screenshot in between
showed the bar under the video half missing (runs rg1217r, rc1217a). backboardd's two-plane 4:2:0 surfaces from 300x300
come from the pool too (lv_vid_pool=0: no).

usage: python mk_vidpool.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/SweetSurface.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''	if (!(gpu && s->bytesPerElement == 4 && s->planeCount <= 1 && s->elementWidth == 1 && s->elementHeight == 1 &&
''', '''	/* lavender (mk_vidpool.py): the window server's turned frames of an upright video: the display scans them as well */
	static int vidPool = -1;
	if (vidPool < 0) {
		vidPool = 1;
		PE_parse_boot_argn("lv_vid_pool", &vidPool, sizeof(vidPool));
	}
	if (gpu && vidPool && (s->pixelFormat == 0x34323066u || s->pixelFormat == 0x34323076u) && s->planeCount == 2 &&
	    s->width >= 300 && s->height >= 300 && s->allocSize <= (16u << 20)) {
		char who[32];
		proc_selfname(who, sizeof(who));
		if (strcmp(who, "backboardd") == 0) {
			static uint32_t told;
			if (told++ < 4) {
				IOLog("SWEET SURF: backboardd's 4:2:0 %ux%u frame from the GPU pool (for the display)\\n", s->width, s->height);
			}
			return true;
		}
	}
	if (!(gpu && s->bytesPerElement == 4 && s->planeCount <= 1 && s->elementWidth == 1 && s->elementHeight == 1 &&
''')
open(p, 'w', newline='').write(s)
print('mk_vidpool: ok')
