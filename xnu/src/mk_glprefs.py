"""lavender: the GL loader also into Settings (patch 1468).

Settings' Notifications page draws app icons with IconServices' CoreImage compositor; without a Metal device
CoreImage takes OpenGL ES, iOS's own EAGLContext has no driver here and Settings died (pc 0 in
CI::GLContext::init, as mediaserverd did before 1383). The default loader list (mk_glsoft.py) now names
Preferences as well; the loader gives it our EAGLContext on softpipe (userland/gpu/patch_glsoft.py,
lv_gl_soft default Preferences). topaz_inject=... still replaces the list.

usage: python mk_glprefs.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/bsd/kern/kern_exec.c'
s = open(path, newline='').read()
old = '''"/usr/lib/libtopaz-inject.dylib mediaserverd", sizeof(exec_inject_conf));'''
assert s.count(old) == 1
s = s.replace(old, '''"/usr/lib/libtopaz-inject.dylib mediaserverd Preferences", sizeof(exec_inject_conf));     /* (mk_glprefs.py) */''')
open(path, 'w', newline='\n').write(s)
print('mk_glprefs: ok')
