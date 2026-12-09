"""lavender: the Venus decoder behind AppleD5500 is on by default (patch 1329).

lv_venus was 0 (off) while the driver grew (patches 1322-1328). Level 7 has now run clean in every test:
YouTube H.264 in Safari (runs va4, va5, vq1, vr1: no errors, ~5.1 ms a frame), a pause and a resume, a
killed mediaserverd in the middle of a video (the session closes, the system goes on), 10 minutes of sleep
after a video, boots without any video (the HEVC probe session of every boot opens and closes). In idle
with the screen off it costs about 16 mW (1346 / 1363 mW with it, 1335 / 1341 without; runs pv0-pv7b) -
at the edge of the noise, so its clocks stay on for now.

boot-args: lv_venus=N (default now 7; 0 = off, VideoToolbox decodes in software as before).

usage: python mk_venusdef.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderVenus.cpp'
s = open(path, newline='').read()
old = '''	uint32_t level = 0;
	PE_parse_boot_argn("lv_venus", &level, sizeof(level));
'''
assert s.count(old) == 1
s = s.replace(old, '''	uint32_t level = 7;                     /* lavender (mk_venusdef.py): AppleD5500 on Venus by default */
	PE_parse_boot_argn("lv_venus", &level, sizeof(level));
''')
open(path, 'w', newline='\n').write(s)
print('mk_venusdef: ok')
