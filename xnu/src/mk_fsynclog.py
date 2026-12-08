"""lavender: log slow fsync() calls (patch 1315).

PosterBoard's store queue spends about half of its first ~12 s in fsync (lv:wait run pw1x:
-[PBFPosterExtensionStoreCoordinator _accessQueue_providerInfoSetObject...] ->
_NSWriteDataToFileWithExtendedAttributes -> fsync, state 0x49), and the lock-screen wallpaper waits
for that queue. This prints the slow ones so the cost can be counted.

boot-arg: lv_fsynclog=MS prints "LV FSYNC process file: N ms -> error" for every fsync/fdatasync
that took MS milliseconds or more (0, the default: nothing).

usage: python mk_fsynclog.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/vfs/vfs_syscalls.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''static int
fsync_common(proc_t p, struct fsync_args *uap, int flags)
{''', '''/* lavender (xnu/src/mk_fsynclog.py): lv_fsynclog=MS prints fsyncs that took MS ms or more */
static uint32_t lv_fsynclog;
static int lv_fsynclog_read;

static int
fsync_common(proc_t p, struct fsync_args *uap, int flags)
{''')

rep('''	AUDIT_ARG(vnpath, vp, ARG_VNODE1);

	error = VNOP_FSYNC(vp, flags, ctx);
''', '''	AUDIT_ARG(vnpath, vp, ARG_VNODE1);

	if (!lv_fsynclog_read) {
		PE_parse_boot_argn("lv_fsynclog", &lv_fsynclog, sizeof(lv_fsynclog));
		lv_fsynclog_read = 1;
	}
	uint64_t lv_t0 = mach_absolute_time();
	error = VNOP_FSYNC(vp, flags, ctx);
	if (lv_fsynclog) {
		uint64_t ns = 0;
		absolutetime_to_nanoseconds(mach_absolute_time() - lv_t0, &ns);
		if (ns >= (uint64_t)lv_fsynclog * NSEC_PER_MSEC) {
			char me[17];
			proc_selfname(me, sizeof(me));
			printf("LV FSYNC %s %s: %llu ms -> %d\\n", me, vp->v_name ? vp->v_name : "?",
			    ns / NSEC_PER_MSEC, error);
		}
	}
''')

open(path, 'w', newline='\n').write(s)
print('ok')
