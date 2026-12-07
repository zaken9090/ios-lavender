"""lavender: an optional CoreWiFi feature-flag file among the root files (patch 1306, DIAG).

CoreWiFi (the auto-join engine inside wifid) logs most of its steps ("AUTO-JOIN: Scanning",
"Scan Channels", "Recent Channels", "Preferred channel is not supported") at the default level,
which the stderr copy (sweetstderr) does not show; only errors come through. Its feature flag
CoreWiFi/DebugLogging raises them all to the error level. The flag lives in the root's
/System/Library/FeatureFlags/Domain/CoreWiFi.plist.

tools/mkpayload.py --rootfiles DIR packs DIR/CoreWiFi.plist when it is there (a copy of the root's
file with DebugLogging = {Enabled = true}; Apple's file, so it stays out of the repo). The kernel
writes it like launchd.plist (patch 1035): the old file kept once as CoreWiFi.plist.lv-orig,
lv_rootrestore=1 puts it back. Without the file in the payload nothing changes.

usage: python mk_rootff.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/topaz_fw.c'
s = open(path, newline='').read()
old = '''		{ "launchd.plist", "/System/Library/xpc/launchd.plist" },
	};'''
new = '''		{ "launchd.plist", "/System/Library/xpc/launchd.plist" },
		/* lavender (mk_rootff.py): CoreWiFi DebugLogging, only when the payload has it */
		{ "CoreWiFi.plist", "/System/Library/FeatureFlags/Domain/CoreWiFi.plist" },
	};'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('ok')
