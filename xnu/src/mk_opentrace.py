"""lavender: lv_opentrace=NAME - every open()/openat() of that process is logged with its result (patch 1379, DIAG).

"LVOPEN NAME: PATH flags F -> error E", at most lv_opentrace_n lines per boot (default 300). Used to see which
files a daemon reads before it gives up quietly (mediaserverd and its camera bundles). Off without the boot-arg.

usage: python mk_opentrace.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


V = f'{tree}/bsd/vfs/vfs_syscalls.c'
patch(V, '''int
open(proc_t p, struct open_args *uap, int32_t *retval)
{''', '''/* lavender (mk_opentrace.py): lv_opentrace=NAME logs the opens of that process */
static char lv_ot_name[32];
static int lv_ot_parsed;
static uint32_t lv_ot_left = 300;

static void
lv_opentrace(vfs_context_t ctx, user_addr_t path, enum uio_seg segflg, int flags, int error)
{
	if (!lv_ot_parsed) {
		if (!PE_parse_boot_argn("lv_opentrace", lv_ot_name, sizeof(lv_ot_name))) {
			lv_ot_name[0] = 0;
		}
		PE_parse_boot_argn("lv_opentrace_n", &lv_ot_left, sizeof(lv_ot_left));
		lv_ot_parsed = 1;
	}
	if (lv_ot_name[0] == 0 || lv_ot_left == 0) {
		return;
	}
	char pname[32];
	proc_name(proc_pid(vfs_context_proc(ctx)), pname, sizeof(pname));
	if (strcmp(pname, lv_ot_name) != 0) {
		return;
	}
	char buf[160];
	size_t len = 0;
	buf[0] = 0;
	if (segflg == UIO_USERSPACE) {
		if (copyinstr(path, buf, sizeof(buf), &len) != 0) {
			buf[sizeof(buf) - 1] = 0;
		}
	} else {
		strlcpy(buf, (const char *)(uintptr_t)path, sizeof(buf));
	}
	lv_ot_left--;
	printf("LVOPEN %s: %s flags %#x -> %d\\n", pname, buf, flags, error);
}

int
open(proc_t p, struct open_args *uap, int32_t *retval)
{''')
patch(V, '''int
openat_internal(vfs_context_t ctx, user_addr_t path, int flags, int mode,''', '''void lv_opentrace(vfs_context_t ctx, user_addr_t path, enum uio_seg segflg, int flags, int error);

static int
openat_internal(vfs_context_t ctx, user_addr_t path, int flags, int mode,''')
patch(V, '''	error = open1at(ctx, ndp, flags, vap, NULL, NULL, retval, fd, AUTH_OPEN_NOAUTHFD);

	kfree_type(typeof(*__open_data), __open_data);
''', '''	error = open1at(ctx, ndp, flags, vap, NULL, NULL, retval, fd, AUTH_OPEN_NOAUTHFD);
	lv_opentrace(ctx, path, segflg, flags, error);

	kfree_type(typeof(*__open_data), __open_data);
''')
print('mk_opentrace: ok')
