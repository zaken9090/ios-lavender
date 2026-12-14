r"""lavender: an optional log-level file for the Camera app among the root files (patch 1449, DIAG).

The Camera app (CameraUI) says why a time-lapse takes no frames, why a capture is refused and so on only at the
info/debug levels, which the log drops by default. tools/mkpayload.py --rootfiles DIR packs DIR/camlog.plist when
it is there; the kernel writes it as /Library/Preferences/Logging/Subsystems/com.apple.camera.plist (a logging
preferences file: Level Enable Debug), the same way as coremedia.plist (mk_rootcm.py): a .lv-none marker when
there was no file, lv_rootrestore=1 moves ours away again. With applog_name=Camera sweetstderr=Camera the app's
whole log then reaches the console. Without the file in the payload nothing changes.

usage: python mk_rootcamlog.py XNU_TREE   (after mk_rootcm.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/topaz_fw.c'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		{ "coremedia.plist", "/private/var/mobile/Library/Preferences/com.apple.coremedia.plist" },''',
    '''		{ "coremedia.plist", "/private/var/mobile/Library/Preferences/com.apple.coremedia.plist" },
		/* lavender (mk_rootcamlog.py): the Camera app's log levels, only when the payload has them */
		{ "camlog.plist", "/Library/Preferences/Logging/Subsystems/com.apple.camera.plist" },''')
open(path, 'w', newline='').write(s)
print('ok')
