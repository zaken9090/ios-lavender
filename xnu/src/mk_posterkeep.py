"""lavender: PosterBoard must not empty Application Support (patch 1487).

On an iPhone PosterBoard lives in a data container: its ~/Library/Application Support is its own, and at every start it
deletes what it does not know there. We have no Sandbox, its home is /var/mobile: at every boot it deleted the folders of
everybody else in /var/mobile/Library/Application Support (run rl12173: FileProvider, UsageTrackingAgent,
com.apple.ProtectedCloudStorage, com.apple.ap.adprivacyd, com.apple.ap.promotedcontentd, com.apple.remotemanagementd).
Databases vanished under their daemons, among them Screen Time's: ScreenTimeAgent aborted in half of the boots it was
started in.

The sandbox would have refused: so do vn_authorize_unlink and vn_authorize_rmdir now (EPERM), for PosterBoard, for names
in that folder that are not its own (PRB..., PBF..., the temporary .dat.nosync...) and all below them.
Boot-arg lv_poster_keep=0: off. Line: "LV KEEP: PosterBoard may not delete PATH" (the first 8).

usage: python mk_posterkeep.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/bsd/vfs/vfs_subr.c'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''int
vn_authorize_unlink(vnode_t dvp, vnode_t vp, struct componentname *cnp, vfs_context_t ctx, __unused void *reserved)
{
#if !CONFIG_MACF
#pragma unused(cnp)
#endif
	int error = 0;
''', '''/* lavender (mk_posterkeep.py): what the sandbox refuses PosterBoard on an iPhone */
static TUNABLE(bool, lv_poster_keep, "lv_poster_keep", true);

static bool
lv_not_posters(vnode_t dvp, const struct componentname *cnp)
{
	static const char base[] = "/private/var/mobile/Library/Application Support";
	static uint32_t told;
	char name[33];

	if (!lv_poster_keep || cnp == NULL || dvp == NULLVP) {
		return false;
	}
	proc_selfname(name, sizeof(name));
	if (strncmp(name, "PosterBoard", sizeof(name)) != 0) {
		return false;
	}
	char *path = zalloc(ZV_NAMEI);
	int len = MAXPATHLEN;
	bool no = false;
	if (vn_getpath(dvp, path, &len) == 0 && strncmp(path, base, sizeof(base) - 1) == 0 &&
	    (path[sizeof(base) - 1] == 0 || path[sizeof(base) - 1] == '/')) {
		/* the first name below the folder: from the path, or the name to delete */
		char first[16] = "";
		if (path[sizeof(base) - 1] == '/') {
			strlcpy(first, path + sizeof(base), sizeof(first));
		} else if (cnp->cn_namelen > 0) {
			size_t n = (size_t)cnp->cn_namelen < sizeof(first) - 1 ? (size_t)cnp->cn_namelen : sizeof(first) - 1;
			memcpy(first, cnp->cn_nameptr, n);
			first[n] = 0;
		}
		no = strncmp(first, "PRB", 3) != 0 && strncmp(first, "PBF", 3) != 0 && strncmp(first, ".dat.nosync", 11) != 0;
		if (no && told < 8) {
			told++;
			printf("LV KEEP: PosterBoard may not delete %s/%.*s\\n", path, (int)cnp->cn_namelen, cnp->cn_nameptr);
		}
	}
	zfree(ZV_NAMEI, path);
	return no;
}

int
vn_authorize_unlink(vnode_t dvp, vnode_t vp, struct componentname *cnp, vfs_context_t ctx, __unused void *reserved)
{
	int error = 0;

	if (lv_not_posters(dvp, cnp)) {
		return EPERM;
	}
''')
sub('''	if (reserved != NULL) {
		panic("Non-NULL reserved argument to vn_authorize_rmdir()");
	}
''', '''	if (reserved != NULL) {
		panic("Non-NULL reserved argument to vn_authorize_rmdir()");
	}
	if (lv_not_posters(dvp, cnp)) {                 /* lavender (mk_posterkeep.py) */
		return EPERM;
	}
''')
open(p, 'w', newline='').write(s)
