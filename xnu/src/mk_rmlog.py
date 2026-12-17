"""lavender: who deletes a file (patch 1487).

Screen Time's store was created and its whole folder deleted under it half a second later (run sc1217b); iOS's logs do not
say by whom. Boot-arg lv_rmlog=TEXT: every removal and rename whose path contains TEXT is printed with the process:
  LV RM: PROC[pid] unlink|rmdir|rename PATH
At most 300 lines a boot. Without the boot-arg: one test of a flag a removal.

usage: python mk_rmlog.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/bsd/vfs/kpi_vfs.c'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''errno_t
VNOP_REMOVE(vnode_t dvp, vnode_t vp, struct componentname * cnp, int flags, vfs_context_t ctx)
{
	int _err;
	struct vnop_remove_args a;
''', '''/* lavender (mk_rmlog.py) */
static TUNABLE_STR(lv_rmlog, 40, "lv_rmlog", "");
static uint32_t lv_rmlog_n;

static void
lv_rm_note(const char *what, vnode_t dvp, const struct componentname *cnp)
{
	if (__probable(lv_rmlog[0] == 0) || lv_rmlog_n >= 300 || dvp == NULLVP || cnp == NULL) {
		return;
	}
	char *path = zalloc(ZV_NAMEI);
	int len = MAXPATHLEN;
	if (vn_getpath(dvp, path, &len) == 0) {
		size_t n = strlen(path), c = cnp->cn_namelen > 0 ? (size_t)cnp->cn_namelen : 0;
		if (n + c + 2 <= MAXPATHLEN) {
			path[n] = '/';
			memcpy(path + n + 1, cnp->cn_nameptr, c);
			path[n + 1 + c] = 0;
		}
		if (strnstr(path, lv_rmlog, MAXPATHLEN) != NULL) {
			char name[33];
			proc_selfname(name, sizeof(name));
			lv_rmlog_n++;
			printf("LV RM: %s[%d] %s %s\\n", name, proc_selfpid(), what, path);
		}
	}
	zfree(ZV_NAMEI, path);
}

errno_t
VNOP_REMOVE(vnode_t dvp, vnode_t vp, struct componentname * cnp, int flags, vfs_context_t ctx)
{
	int _err;
	struct vnop_remove_args a;

	lv_rm_note("unlink", dvp, cnp);
''')
sub('''	struct vnop_compound_remove_args a;
	int no_vp = (*vpp == NULLVP);
''', '''	struct vnop_compound_remove_args a;
	int no_vp = (*vpp == NULLVP);

	lv_rm_note("unlink", dvp, &ndp->ni_cnd);
''')
sub('''	int _err;
	struct vnop_rmdir_args a;
''', '''	int _err;
	struct vnop_rmdir_args a;

	lv_rm_note("rmdir", dvp, cnp);
''')
i = s.index('\nVNOP_COMPOUND_RMDIR(')
j = s.index('\n\n', s.index('struct vnop_compound_rmdir_args a;', i))
s = s[:j] + '\n\n\tlv_rm_note("rmdir", dvp, &ndp->ni_cnd);' + s[j:]
for fn, args in (('VNOP_RENAME', 'vnop_rename_args'), ('VNOP_RENAMEX', 'vnop_renamex_args')):
    i = s.index('\n' + fn + '(')
    j = s.index('\n', s.index('struct ' + args + ' a;', i))
    s = s[:j] + '\n\n\tlv_rm_note("rename", fdvp, fcnp);' + s[j:]
open(p, 'w', newline='').write(s)
