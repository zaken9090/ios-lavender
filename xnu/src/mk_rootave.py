r"""lavender: an optional AVE log configuration among the root files (patch 1407, DIAG).

AppleVideoEncoder.bundle (VideoToolbox's H.264 / HEVC encoder over AppleAVE2Driver) writes its own log only
for the log ids a configuration file turns on; it reads the first of /tmp/ave_log.cfg,
/var/mobile/Media/DCIM/ave_log.cfg, /var/folders/ave/ave_log.cfg when an encoder instance is made
(lines "LOG_ID_<id>=<level>", level 3 error .. 7 debug).

tools/mkpayload.py --rootfiles DIR packs DIR/ave_log.cfg when it is there; the kernel writes it as
/private/var/mobile/Media/DCIM/ave_log.cfg (mediaserverd can read there), the same way as coremedia.plist
(mk_rootcm.py: a marker when there was none, lv_rootrestore=1 moves ours away). Without the file in the
payload nothing changes.

usage: python mk_rootave.py XNU_TREE   (after mk_rootcm.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/topaz_fw.c'
s = open(path, newline='').read()
old = '''		{ "coremedia.plist", "/private/var/mobile/Library/Preferences/com.apple.coremedia.plist" },
'''
assert s.count(old) == 1
s = s.replace(old, old + '''		/* lavender (mk_rootave.py): the AVE encoder's log switches, only when the payload has them */
		{ "ave_log.cfg", "/private/var/mobile/Media/DCIM/ave_log.cfg" },
''')
open(path, 'w', newline='\n').write(s)
print('mk_rootave: ok')
