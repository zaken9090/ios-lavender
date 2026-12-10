"""lavender: boot-arg glhwastc=0 - ASTC textures decoded by Mesa on the CPU, not by the GPU (eagl.c).

CoreAnimation uploads the wallpapers' snapshots as ASTC 4x4, 1125x2436 (glCompressedTexImage2D 0x93b0, 2.75 MB),
two of them at every unlock. From 2026-12-03 to 2026-12-10 Mesa's a5xx driver offered no hardware ASTC
(userland/mesa/freedreno-a5xx-noastc.patch) and the state tracker decoded each to RGBA8 on the CPU: ~210 ms a
texture, one backboardd frame of ~430 ms in the middle of the unlock swipe (user, 2026-12-10; runs ul1210a-c:
"tl: slow glCompressedTexImage2D", glslow=30000). The reason for that patch did not hold: the purple cards were
ImageIO's ATX layout (METAL-PLAN, 2026-12-03) and lvmtl's self-test T19 sampled a block it had not written.
With the GPU's ASTC (run ua1210b) the uploads take < 30 ms, the swipe's longest gap is 60 ms and the screenshots
are the same pixel for pixel (ua1210a / ua1210b).

glhwastc=0 sets FD_A5XX_ASTC=0 for backboardd's Mesa (LVMetal does the same for its processes): as before.

usage: python patch_hwastc.py EAGL_C   (after patch_tc.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		if (strstr(arguments, "gltc=0") == NULL) {''', '''		if (strstr(arguments, "glhwastc=0") != NULL) {
			/* lavender: ASTC decoded by Mesa on the CPU (patch_hwastc.py) */
			setenv("FD_A5XX_ASTC", "0", 1);
			say("redwood-gl: in the environment: FD_A5XX_ASTC=0 (glhwastc=0: ASTC decoded on the CPU)\\n");
		}
		if (strstr(arguments, "gltc=0") == NULL) {''')
open(path, 'w', newline='').write(s)
print('patch_hwastc: ok')
