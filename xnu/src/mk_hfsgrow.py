"""lavender: the iOS volume fills its whole partition (patch 1289).

Black screen with the spinner at unlock (runs pmM, pmMWB, rw1, wi1; user report 2026-12-07): SpringBoard and
duetexpertd exit(1) in ProactiveSupport's -[_PASSqliteDefaultErrorHandler _handle_SQLITE_FULL:...] ("Exiting due to
SQLITE_FULL error" - the return address lands in the next function, _handle_SQLITE_CORRUPT, which first misled
LEFTOVERS). The volume is full: tools/mkiosroot.sh makes the HFS image 16 GiB, the userdata partition is 52087 MiB,
and every boot already says "hfs: set VeryLowDisk: vol:iOSRoot, freeblks:34000-85000, dangerlimit:131072"; the free
space shrinks 2-3k blocks a boot until iOS purges something, the crashes sit at the low points.

Now, once the root volume is mounted read-write, a kernel thread grows it to the end of the device with the HFS
resize code iOS/macOS use on live volumes (hfs_extendfs: journaled HFS+ only, bitmap extended, alternate volume
header moved). Only when the device is more than 64 MiB larger; logs before/after. The free block reserve is
recomputed from the new size (the root low-disk limits are fixed sizes: 512 MiB danger, 1 GiB warning).

boot-arg lv_hfs_grow: 1 = grow (default), 0 = leave the volume as it is.

usage: python mk_hfsgrow.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/bsd/sweet_hfs/core/hfs_vfsops.c'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''int
hfs_mount(struct mount *mp, vnode_t devvp, user_addr_t data, vfs_context_t context)
{
''', '''/*
 * lavender (mk_hfsgrow.py): grow the root volume to the end of its partition (16 GiB image in a 52 GiB
 * userdata partition; a full volume made SpringBoard exit on SQLITE_FULL). boot-arg lv_hfs_grow.
 */
extern kern_return_t kernel_thread_start(void (*)(void *, int), void *, thread_t *);
extern void thread_deallocate(thread_t);
static struct mount *lv_grow_mp;

static void
lv_hfs_grow_thread(__unused void *arg, __unused int wr)
{
	for (int tries = 0; tries < 120; tries++) {
		IOSleep(tries == 0 ? 15000 : 1000);
		struct mount *mp = lv_grow_mp;
		struct hfsmount *hfsmp = mp ? VFSTOHFS(mp) : NULL;
		if (hfsmp == NULL || (hfsmp->hfs_flags & HFS_READ_ONLY) || vfs_isrdonly(mp)) {
			continue;                       /* not read-write yet */
		}
		vfs_context_t ctx = vfs_context_kernel();
		uint32_t ss = 0;
		uint64_t sc = 0;
		if (VNOP_IOCTL(hfsmp->hfs_devvp, DKIOCGETBLOCKSIZE, (caddr_t)&ss, 0, ctx) ||
		    VNOP_IOCTL(hfsmp->hfs_devvp, DKIOCGETBLOCKCOUNT, (caddr_t)&sc, 0, ctx) || ss == 0) {
			printf("LV HFS grow: device size unknown\\n");
			return;
		}
		uint64_t dev = (uint64_t)ss * sc;
		uint64_t cur = (uint64_t)hfsmp->totalBlocks * hfsmp->blockSize;
		uint64_t want = dev - dev % 4096;
		want -= want % hfsmp->blockSize;
		printf("LV HFS grow: %s %llu MiB, %u of %u blocks free (block %u); device %llu MiB\\n", hfsmp->vcbVN,
		    cur >> 20, hfsmp->freeBlocks, hfsmp->totalBlocks, hfsmp->blockSize, dev >> 20);
		if (want <= cur + (64ull << 20)) {
			return;
		}
		int e = hfs_extendfs(hfsmp, want, ctx);
		if (e == 0) {
			hfsmp->reserveBlocks = ((u_int64_t)hfsmp->totalBlocks * HFS_MINFREE) / 100;
			hfsmp->reserveBlocks = MIN(hfsmp->reserveBlocks, HFS_MAXRESERVE / hfsmp->blockSize);
		}
		printf("LV HFS grow: hfs_extendfs to %llu MiB: error %d; now %u of %u blocks free\\n", want >> 20, e,
		    hfsmp->freeBlocks, hfsmp->totalBlocks);
		return;
	}
	printf("LV HFS grow: the root volume never became writable\\n");
}

static void
lv_hfs_grow_arm(struct mount *mp)
{
	static int armed;
	uint32_t on = 1;
	(void)PE_parse_boot_argn("lv_hfs_grow", &on, sizeof(on));
	if (on == 0 || armed || !(vfs_flags(mp) & MNT_ROOTFS)) {
		return;
	}
	armed = 1;
	lv_grow_mp = mp;
	thread_t th;
	if (kernel_thread_start(lv_hfs_grow_thread, NULL, &th) == KERN_SUCCESS) {
		thread_deallocate(th);
	}
}

int
hfs_mount(struct mount *mp, vnode_t devvp, user_addr_t data, vfs_context_t context)
{
''')
sub('''out:
	if (retval == 0) {
		(void)hfs_statfs(mp, vfs_statfs(mp), context);
	}
	return (retval);
}''', '''out:
	if (retval == 0) {
		(void)hfs_statfs(mp, vfs_statfs(mp), context);
		lv_hfs_grow_arm(mp);                    /* lavender: mk_hfsgrow.py */
	}
	return (retval);
}''')
open(path, 'w', newline='\n').write(s)
print('ok')
