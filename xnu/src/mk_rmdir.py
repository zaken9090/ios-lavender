"""lavender: the folder of Screen Time's store (patch 1486).

ScreenTimeAgent aborted in half of the boots it was started in (30 of 60): Core Data could not create
/var/mobile/Library/Application Support/com.apple.remotemanagementd/RMAdminStore-Local.sqlite because the folder does not
exist (its own log, run sc1217a). Our installation never ran what makes the folder on a restored iPhone. The kernel's installer makes it when missing,
owned by mobile.

usage: python mk_rmdir.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/bsd/dev/topaz_fw.c'
s = open(p, newline='').read()
a = '''	/* lavender: root files from the payload, the old one kept once as <path>.lv-orig (xnu/src/mk_rootfiles.py) */
'''
assert s.count(a) == 1
s = s.replace(a, '''	{
		/* lavender (mk_rmdir.py): a folder iOS expects and our installation lacks */
		static const char up[] = "/private/var/mobile/Library/Application Support";
		static const char rm[] = "/private/var/mobile/Library/Application Support/com.apple.remotemanagementd";
		if (lv_exists(up) && !lv_exists(rm)) {
			int md = sweet_mkdir(rm, 0755);
			printf("LVINSTALL %s: made %d, owner %d\\n", rm, md, md == 0 ? lv_chown_mobile(rm) : 0);
		}
	}
''' + a)
a = '\t\tVATTR_SET(&va, va_mode, 0600);\n'
assert s.count(a) == 1
s = s.replace(a, '\t\tVATTR_SET(&va, va_mode, vnode_isdir(vp) ? 0755 : 0600);     /* (mk_rmdir.py) */\n')
open(p, 'w', newline='\n').write(s)
