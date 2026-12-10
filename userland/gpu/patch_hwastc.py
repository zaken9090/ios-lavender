"""lavender: boot-arg glhwastc=1 - ASTC textures decoded by the GPU, not by Mesa on the CPU (eagl.c).

CoreAnimation uploads the wallpapers' snapshots as ASTC 4x4, 1125x2436 (glCompressedTexImage2D 0x93b0, 2.75 MB),
two of them at every unlock. Mesa's a5xx driver offers no hardware ASTC (userland/mesa/freedreno-a5xx-noastc.patch),
so the state tracker decodes each to RGBA8 on the CPU: ~210 ms a texture, one backboardd frame of ~430 ms in the
middle of the unlock swipe (user, 2026-12-10; runs ul1210a-c: "tl: slow glCompressedTexImage2D", glslow=30000).

glhwastc=1 sets FD_A5XX_ASTC=1 for backboardd's Mesa: the blocks go to the texture as they are.

usage: python patch_hwastc.py EAGL_C   (after patch_tc.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		if (strstr(arguments, "gltc=0") == NULL) {''', '''		if (strstr(arguments, "glhwastc=1") != NULL) {
			/* lavender: ASTC decoded by the GPU (patch_hwastc.py) */
			setenv("FD_A5XX_ASTC", "1", 0);
			say("redwood-gl: in the environment: FD_A5XX_ASTC=1 (glhwastc=1: ASTC decoded by the GPU)\\n");
		}
		if (strstr(arguments, "gltc=0") == NULL) {''')
open(path, 'w', newline='').write(s)
print('patch_hwastc: ok')
