r"""lavender: an optional com.apple.coremedia preferences file among the root files (patch 1396, DIAG).

CMCapture and H10ISP write their failure reasons (FigCaptureSession "failed to start graph ... err",
H10ISP's SetVideoOutputConfigurations errors) only when their debug switches in the com.apple.coremedia
domain are on (H10ISPStdOutLogging, H10ISPVerboseLogging, capturesession_trace, ...). The Camera app's
session start fails inside CMCapture without a word otherwise.

tools/mkpayload.py --rootfiles DIR packs DIR/coremedia.plist when it is there; the kernel writes it as
/private/var/mobile/Library/Preferences/com.apple.coremedia.plist. An existing file is kept once as
.lv-orig (lv_rootrestore=1 puts it back, as for the other root files); when there was none, a marker
.lv-none is left and lv_rootrestore=1 moves the written file away to .lv-off. Without the file in the
payload nothing changes.

usage: python mk_rootcm.py XNU_TREE   (after mk_rootff.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/topaz_fw.c'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		{ "CoreWiFi.plist", "/System/Library/FeatureFlags/Domain/CoreWiFi.plist" },
	};''', '''		{ "CoreWiFi.plist", "/System/Library/FeatureFlags/Domain/CoreWiFi.plist" },
		/* lavender (mk_rootcm.py): CMCapture / H10ISP debug switches, only when the payload has them */
		{ "coremedia.plist", "/private/var/mobile/Library/Preferences/com.apple.coremedia.plist" },
	};''')
sub('''		if (restore) {
			if (lv_exists(kept)) {
				printf("LVINSTALL restore %s -> %d\\n", rootf[i].path, lv_copy(kept, rootf[i].path));
			}
			continue;
		}''', '''		char none[96];
		snprintf(none, sizeof(none), "%s.lv-none", rootf[i].path);
		if (restore) {
			if (lv_exists(kept)) {
				printf("LVINSTALL restore %s -> %d\\n", rootf[i].path, lv_copy(kept, rootf[i].path));
			} else if (lv_exists(none) && lv_exists(rootf[i].path)) {
				/* (mk_rootcm.py) there was no file before ours: ours moved away */
				extern int sweet_rename(const char *from, const char *to);
				char off[96];
				snprintf(off, sizeof(off), "%s.lv-off", rootf[i].path);
				printf("LVINSTALL restore %s: none before, moved to .lv-off -> %d\\n", rootf[i].path,
				    sweet_rename(rootf[i].path, off));
			}
			continue;
		}''')
sub('''		if (!lv_exists(kept)) {
			int err = lv_copy(rootf[i].path, kept);''', '''		if (!lv_exists(kept) && (!lv_exists(rootf[i].path) || lv_exists(none))) {
			/* (mk_rootcm.py) nothing there to keep (or the file is ours from an earlier boot): a marker, then ours */
			int wn = lv_exists(none) ? 0 : lv_write(none, (const uint8_t *)"", 0);
			int w = lv_write(rootf[i].path, d, size);
			printf("LVINSTALL %s (none before, marker %d) -> %d\\n", rootf[i].path, wn, w);
			changed += w == 0;
			continue;
		}
		if (!lv_exists(kept)) {
			int err = lv_copy(rootf[i].path, kept);''')
open(path, 'w', newline='\n').write(s)
print('mk_rootcm: ok')
