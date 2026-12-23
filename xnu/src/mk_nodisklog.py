"""lavender: the console log is not written into the root volume's last megabytes (patch 1602).

The kernel wrote its console log every 10 s to the last 4100 KiB of the userdata partition (the log ring of the
port this one began from: for reading a dead boot from a recovery; boot-arg sweetlog). Since patch 1289 the iOS
volume fills the whole partition (hfs_extendfs to the end of the device), so those megabytes are the end of the
volume: its alternate volume header was written over every 10 s, and whatever HFS would one day place in its
last blocks - it has not needed them yet on a volume with 30 GiB free, its allocation pointer moves on with every
file - would have been overwritten too. (Seen first in EminT01/ios-tulip, a port built on this one for a 32 GB
phone, whose patch 2007 ends the disk before the ring.)

New: the ring is not written unless sweetlog=1 asks for it (the USB log is how this port is read); an existing
volume is left as it is, HFS rewrites its alternate header by itself. Once per boot the kernel says how many of
the volume's last blocks are in use: "LV HFS: of the volume's last N blocks ... M are in use" - 1 is the header's
own block; more would be files to look at.

usage: python mk_nodisklog.py XNU_TREE   (after mk_showdone.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(tree + '/bsd/dev/sweet_ufs.c', [(
    '''	uint32_t on = 1;
	thread_t thread;

	PE_parse_boot_argn("sweetlog", &on, sizeof(on));
''',
    '''	/* lavender (mk_nodisklog.py): off unless asked for - the partition's last megabytes belong to the root
	 * volume since it fills the partition (mk_hfsgrow.py) */
	uint32_t on = 0;
	thread_t thread;

	PE_parse_boot_argn("sweetlog", &on, sizeof(on));
''', 1),
])

patch(tree + '/bsd/sweet_hfs/core/hfs_vfsops.c', [(
    '''		if (want <= cur + (64ull << 20)) {
			return;
		}
		int e = hfs_extendfs(hfsmp, want, ctx);
''',
    '''		if (cur + (64ull << 20) > dev && hfsmp->blockSize != 0) {
			/* (mk_nodisklog.py) the console log ring was written to the partition's last 4100 KiB, which this
			 * volume owns: what of it does HFS use? (1: the alternate volume header's block) */
			const uint32_t n = (uint32_t)(((4100ull << 10) + hfsmp->blockSize - 1) / hfsmp->blockSize);
			u_int32_t used = 0;
			if (hfsmp->totalBlocks > n) {
				int lf = hfs_systemfile_lock(hfsmp, SFL_BITMAP, HFS_SHARED_LOCK);
				int ce = hfs_count_allocated(hfsmp, hfsmp->totalBlocks - n, n, &used);
				hfs_systemfile_unlock(hfsmp, lf);
				printf("LV HFS: of the volume's last %u blocks (where the console log ring was written) %u are in "
				    "use (error %d)\\n", n, used, ce);
			}
		}
		if (want <= cur + (64ull << 20)) {
			return;
		}
		int e = hfs_extendfs(hfsmp, want, ctx);
''', 1),
])
print('mk_nodisklog: ok')
