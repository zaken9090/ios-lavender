"""lavender: the GL loader also into the photo analysis daemons (patch 1548).

mediaanalysisd died after camera use (2026-12-19, pc 0 in CI::GLContext::init): it looks at new photos with CoreImage, has no Metal
device here, and iOS's EAGLContext has no driver. The same fault as Settings had (patch 1468), the same answer: our EAGLContext on
softpipe. photoanalysisd is its sibling.

usage: python mk_glanalysis.py XNU_TREE (after mk_glprefs.py)
"""
import sys

path = f'{sys.argv[1]}/bsd/kern/kern_exec.c'
s = open(path, newline='').read()
old = '''mediaserverd Preferences", sizeof(exec_inject_conf));'''
assert s.count(old) == 1
s = s.replace(old, '''mediaserverd Preferences mediaanalysisd photoanalysisd", sizeof(exec_inject_conf));''')
open(path, 'w', newline='\n').write(s)
print('mk_glanalysis: ok')
