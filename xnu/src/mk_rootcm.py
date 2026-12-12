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
			int wo = strncmp(rootf[i].path, "/private/var/mobile/", 20) == 0 ? lv_chown_mobile(rootf[i].path) : 0;
			printf("LVINSTALL %s (none before, marker %d) -> %d, owner mobile %d\\n", rootf[i].path, wn, w, wo);
			changed += w == 0;
			continue;
		}
		if (!lv_exists(kept)) {
			int err = lv_copy(rootf[i].path, kept);''')
# the preferences file belongs to mobile (cfprefsd reads a user's domain only from files the user owns)
sub('''/* 0 written, -1 already so, else errno */
static int
lv_write(''', '''/* lavender (mk_rootcm.py): a file given to mobile (501) */
static int
lv_chown_mobile(const char *path)
{
	vfs_context_t ctx = vfs_context_kernel();
	vnode_t vp = NULLVP;
	int err = vnode_lookup(path, 0, &vp, ctx);
	if (err == 0) {
		struct vnode_attr va;
		VATTR_INIT(&va);
		VATTR_SET(&va, va_uid, 501);
		VATTR_SET(&va, va_gid, 501);
		VATTR_SET(&va, va_mode, 0600);
		err = vnode_setattr(vp, &va, ctx);
		vnode_put(vp);
	}
	return err;
}

/* 0 written, -1 already so, else errno */
static int
lv_write(''')
# (an unchanged file is skipped before: ours from an earlier boot still gets its owner)
sub('''		const uint8_t *d = lavender_fw(rootf[i].name, &size);
		if (d == NULL || lv_same(rootf[i].path, d, size)) {
			continue;
		}''', '''		const uint8_t *d = lavender_fw(rootf[i].name, &size);
		if (d != NULL && lv_exists(none) && strncmp(rootf[i].path, "/private/var/mobile/", 20) == 0) {
			(void)lv_chown_mobile(rootf[i].path);
		}
		if (d == NULL || lv_same(rootf[i].path, d, size)) {
			continue;
		}''')
open(path, 'w', newline='\n').write(s)
print('mk_rootcm: ok')
