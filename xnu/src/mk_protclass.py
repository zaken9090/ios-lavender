"""lavender: F_GETPROTECTIONCLASS answers "class D" (no protection) on a file system without content protection.

driverkitd is killed by jetsam at every boot (CRASH ... memory: footprint 7008 KB, limit 6 MB - Apple's Global daemon
limit): it reads a dext's executable (AppleBCMWLAN, 4 MB) with NSDataReadingMappedIfSafe, and Foundation
(_NSReadBytesFromFileWithExtendedAttributes) maps a file only when fcntl(fd, F_GETPROTECTIONCLASS) succeeds with a
class other than A, the volume is local and not removable, and the file's compression type allows it. Our root is HFS
without content protection: the fcntl failed with ENOTSUP, so every "mapped if safe" read in the system became a
read into dirty memory. APFS on an iPhone answers the file's class; an unprotected file is class D.

usage: python mk_protclass.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/bsd/kern/kern_descrip.c'
s = open(p, newline='').read()
old = '''			if (VATTR_IS_SUPPORTED(&va, va_dataprotect_class)) {
				*retval = va.va_dataprotect_class;
			} else {
				error = ENOTSUP;
			}
'''
assert s.count(old) == 1
s = s.replace(old, '''			if (VATTR_IS_SUPPORTED(&va, va_dataprotect_class)) {
				*retval = va.va_dataprotect_class;
			} else {
#if defined(ARM64_BOARD_CONFIG_SWEET)
				/* (mk_protclass.py) no content protection here: the file is unprotected, class D */
				*retval = 4; /* PROTECTION_CLASS_D */
#else
				error = ENOTSUP;
#endif
			}
''')
open(p, 'w', newline='\n').write(s)
print('ok')
