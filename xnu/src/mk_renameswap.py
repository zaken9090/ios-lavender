"""lavender: renamex_np(RENAME_SWAP) on HFS by three renames (patch 1314).

iOS expects APFS, which swaps two names atomically (renamex_np RENAME_SWAP). Our root is HFS+
(hfs-627), whose renamex answers ENOTSUP for VFS_RENAME_SWAP. lsd logs "could not swap old and
new staging directories: [45: Operation not supported]" on every boot, and PosterBoard builds its
switcher configuration "for the first time" on every boot (selectedConfiguration (null), new
descriptor versions each boot) - a lost swap would explain both.

When the file system answers ENOTSUP for a swap, the kernel now swaps by three renames:
from -> from.lvswap.PID.N (exclusive), to -> from, from.lvswap.PID.N -> to, putting things back
if a step fails. Not atomic across a crash (a crash in between leaves the temporary name), but
the same for every other process while it runs, which is what callers need.

boot-args: lv_renameswap=0 answers ENOTSUP as before; lv_swaplog=N prints the first N swaps
("LV SWAP process: from <-> to -> error").

usage: python mk_renameswap.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/vfs/vfs_syscalls.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''int
renameatx_np(__unused proc_t p, struct renameatx_np_args *uap, __unused int32_t *retval)
{
	if (uap->flags & ~(RENAME_SECLUDE | RENAME_EXCL | RENAME_SWAP | RENAME_NOFOLLOW_ANY)) {
		return EINVAL;
	}

	if ((uap->flags & (RENAME_EXCL | RENAME_SWAP)) == (RENAME_EXCL | RENAME_SWAP)) {
		return EINVAL;
	}

	return renameat_internal(vfs_context_current(), uap->fromfd, uap->from,
	           uap->tofd, uap->to, UIO_USERSPACE, uap->flags);
}''', '''/* lavender (xnu/src/mk_renameswap.py): RENAME_SWAP by three renames where the file system has none (HFS) */
static uint32_t lv_renameswap = 1, lv_swaplog;
static int lv_renameswap_read;
static uint32_t lv_swapseq;

static int
lv_rename_swap(int fromfd, user_addr_t from, int tofd, user_addr_t to, u_int flags)
{
	vfs_context_t ctx = vfs_context_current();
	u_int keep = flags & RENAME_NOFOLLOW_ANY;
	char *f = kalloc_data(MAXPATHLEN, Z_WAITOK | Z_ZERO);
	char *t = kalloc_data(MAXPATHLEN, Z_WAITOK | Z_ZERO);
	char *tmp = kalloc_data(MAXPATHLEN, Z_WAITOK | Z_ZERO);
	size_t len = 0;
	int error, e2;

	if (f == NULL || t == NULL || tmp == NULL) {
		error = ENOMEM;
		goto out;
	}
	if ((error = copyinstr(from, f, MAXPATHLEN, &len)) != 0 ||
	    (error = copyinstr(to, t, MAXPATHLEN, &len)) != 0) {
		goto out;
	}
	len = strlen(f);
	while (len > 1 && f[len - 1] == '/') {      /* "dir/" -> "dir": the temporary name goes beside it */
		f[--len] = 0;
	}
	if (len == 0 || snprintf(tmp, MAXPATHLEN, "%s.lvswap.%d.%u", f, proc_selfpid(),
	    os_atomic_inc_orig(&lv_swapseq, relaxed)) >= MAXPATHLEN) {
		error = ENAMETOOLONG;
		goto out;
	}
	/* 1: from -> tmp (exclusive; fails as the swap would when from is missing) */
	error = renameat_internal(ctx, fromfd, CAST_USER_ADDR_T(f), fromfd, CAST_USER_ADDR_T(tmp),
	    UIO_SYSSPACE, RENAME_EXCL | keep);
	if (error) {
		goto out;
	}
	/* 2: to -> from */
	error = renameat_internal(ctx, tofd, CAST_USER_ADDR_T(t), fromfd, CAST_USER_ADDR_T(f),
	    UIO_SYSSPACE, RENAME_EXCL | keep);
	if (error) {
		(void)renameat_internal(ctx, fromfd, CAST_USER_ADDR_T(tmp), fromfd, CAST_USER_ADDR_T(f),
		    UIO_SYSSPACE, keep);
		goto out;
	}
	/* 3: tmp -> to */
	error = renameat_internal(ctx, fromfd, CAST_USER_ADDR_T(tmp), tofd, CAST_USER_ADDR_T(t),
	    UIO_SYSSPACE, RENAME_EXCL | keep);
	if (error) {
		e2 = renameat_internal(ctx, fromfd, CAST_USER_ADDR_T(f), tofd, CAST_USER_ADDR_T(t),
		    UIO_SYSSPACE, keep);
		if (e2 == 0) {
			(void)renameat_internal(ctx, fromfd, CAST_USER_ADDR_T(tmp), fromfd, CAST_USER_ADDR_T(f),
			    UIO_SYSSPACE, keep);
		}
	}
out:
	if (lv_swaplog) {
		char me[17];
		lv_swaplog--;
		proc_selfname(me, sizeof(me));
		printf("LV SWAP %s: %s <-> %s -> %d\\n", me, f ? f : "?", t ? t : "?", error);
	}
	if (f) {
		kfree_data(f, MAXPATHLEN);
	}
	if (t) {
		kfree_data(t, MAXPATHLEN);
	}
	if (tmp) {
		kfree_data(tmp, MAXPATHLEN);
	}
	return error;
}

int
renameatx_np(__unused proc_t p, struct renameatx_np_args *uap, __unused int32_t *retval)
{
	if (uap->flags & ~(RENAME_SECLUDE | RENAME_EXCL | RENAME_SWAP | RENAME_NOFOLLOW_ANY)) {
		return EINVAL;
	}

	if ((uap->flags & (RENAME_EXCL | RENAME_SWAP)) == (RENAME_EXCL | RENAME_SWAP)) {
		return EINVAL;
	}

	int error = renameat_internal(vfs_context_current(), uap->fromfd, uap->from,
	    uap->tofd, uap->to, UIO_USERSPACE, uap->flags);
	if (error == ENOTSUP && (uap->flags & RENAME_SWAP)) {
		if (!lv_renameswap_read) {
			PE_parse_boot_argn("lv_renameswap", &lv_renameswap, sizeof(lv_renameswap));
			PE_parse_boot_argn("lv_swaplog", &lv_swaplog, sizeof(lv_swaplog));
			lv_renameswap_read = 1;
		}
		if (lv_renameswap) {
			error = lv_rename_swap(uap->fromfd, uap->from, uap->tofd, uap->to, uap->flags);
		}
	}
	return error;
}''')

open(path, 'w', newline='\n').write(s)
print('ok')
