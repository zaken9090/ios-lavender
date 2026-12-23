"""lavender: boot-arg gl_bo_trim=MS - backboardd's Mesa empties its cache of freed GPU buffers MS after the last one (eagl.c).

Mesa looks at that cache only when a buffer is freed and leaves what was freed in the last second, so a program that lets
many go at once and then stops drawing keeps them all (userland/mesa/freedreno-botrim.patch; mediaserverd after iOS's camera
preparation at boot: 230 MB). LVMetal's processes have the timer by default (lv_bo_trim, 3000 ms). backboardd draws all the
time and has no memory limit: not by default there, gl_bo_trim=MS sets FD_BO_TRIM_MS for it.

usage: python patch_botrim.py EAGL_C   (after patch_hwastc.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
old = '''		if (strstr(arguments, "glhwastc=0") != NULL) {'''
new = '''		{
			/* lavender: the cache of freed GPU buffers emptied in idle (patch_botrim.py) */
			const char *trim = strstr(arguments, "gl_bo_trim=");
			if (trim != NULL) {
				char ms[16];
				snprintf(ms, sizeof(ms), "%d", atoi(trim + 11));
				setenv("FD_BO_TRIM_MS", ms, 1);
				say("redwood-gl: in the environment: FD_BO_TRIM_MS (gl_bo_trim: the buffer cache emptied in idle)@NL@");
			}
		}
		if (strstr(arguments, "glhwastc=0") != NULL) {'''.replace('@NL@', chr(92) + 'n')
assert s.count(old) == 1, s.count(old)
open(path, 'w', newline='').write(s.replace(old, new))
print('patch_botrim: ok')
