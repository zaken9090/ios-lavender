"""lavender: lv_recorder on by default (patch 1509).

1382 (mk_recorder.py) removes the first project's StartRecorderServer=false from MediaToolbox's
SubServerConfiguration.plist files only with boot-arg lv_recorder=1. A root flashed fresh from the root image
still has the key: mediaserverd then never checks in com.apple.coremedia.flashlight and SpringBoard's main thread
waits in -[AVFlashlight init] for ever - the logo goes, the display stays off and the side button does nothing
(2026-12-18, after the Android capture). The original iOS files have no such key, so removing it is always right:
the default is now 1 (lv_recorder=0 leaves the files alone; lv_rootrestore=1 still puts the old ones back).

usage: python mk_recdefault.py XNU_TREE   (after mk_recorder.py)
"""
import sys

path = f'{sys.argv[1]}/bsd/dev/topaz_fw.c'
s = open(path, newline='').read()
old = '''			uint32_t rec = 0;
			PE_parse_boot_argn("lv_recorder", &rec, sizeof(rec));'''
new = '''			uint32_t rec = 1;	/* lavender (mk_recdefault.py): on by default, lv_recorder=0 off */
			PE_parse_boot_argn("lv_recorder", &rec, sizeof(rec));'''
assert s.count(old) == 1, s.count(old)
open(path, 'w', newline='').write(s.replace(old, new))
print('ok')
