"""lavender: the GL loader into mediaserverd by default (patch 1383).

kern.exec_inject starts from the boot-arg topaz_inject; without it nothing was inserted. Default now
"/usr/lib/libtopaz-inject.dylib mediaserverd": the loader gives mediaserverd our EAGLContext on softpipe
(userland/gpu/patch_glsoft.py, boot-arg lv_gl_soft), so CoreImage in the capture servers has a working
OpenGL ES context. topaz_inject=0 (or any value) replaces the default.

usage: python mk_glsoft.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/kern/kern_exec.c'
s = open(path, newline='').read()
old = '''			strlcpy(exec_inject_conf, arg, sizeof(exec_inject_conf));
		}
		exec_inject_loaded = 1;'''
new = '''			strlcpy(exec_inject_conf, arg, sizeof(exec_inject_conf));
		} else if (exec_inject_conf[0] == 0) {
			/* lavender (xnu/src/mk_glsoft.py): the GL loader for CoreImage in mediaserverd (softpipe) */
			strlcpy(exec_inject_conf, "/usr/lib/libtopaz-inject.dylib mediaserverd", sizeof(exec_inject_conf));
		}
		exec_inject_loaded = 1;'''
assert s.count(old) == 1
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('mk_glsoft: ok')
