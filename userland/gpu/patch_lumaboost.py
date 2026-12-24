"""lavender: CoreAnimation's luma boost is off for this panel (eagl.c, glluma=1: on, as iOS has it for the iPhone X).

Below 20 nits CoreAnimation lifts the dark tones of the whole picture ("luma boost", its function 66) on the
phones of a list, the ones with OLED panels; the iPhone X whose software this is is one of them. While the boost
is on, the display takes no layer of its own: every frame is composed by the window server, the camera's pictures
too, and a layer comes back to the display only as many frames after an interruption as that lasted.

Here that is all it does. CoreAnimation's OpenGL ES renderer has no shader for the boost (it binds nothing and
the draw has no program; it is not drawn), and the panel is an LCD, which the boost is not meant for. But in a
dark room auto-brightness goes under 20 nits, and then every change of the camera's mode had the window server
turn the new session's packed pictures into textures: six frames of the fade into Video 230 ms instead of 108
(runs q22e90 / q22e91, brightness bar at its minimum), and the same for anything else the display would take.

The window server's environment gets CA_DISABLE_LUMA_BOOST=1, CoreAnimation's own switch, unless it has one.

usage: python patch_lumaboost.py EAGL_C   (after patch_sysmem.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'

old = '''		for (argument = arguments; (argument = strstr(argument, "glenv=")) != NULL; argument += 6) {'''
new = '''		if (strstr(arguments, "glluma=1") == NULL) {
			/* lavender (patch_lumaboost.py): no luma boost under 20 nits - an LCD, and it keeps layers off the display */
			setenv("CA_DISABLE_LUMA_BOOST", "1", 0);
			say("redwood-gl: in the environment by default: CA_DISABLE_LUMA_BOOST=1 (glluma=1: CoreAnimation's luma boost)@NL@");
		}
'''.replace('@NL@', NL) + old
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('ok')
