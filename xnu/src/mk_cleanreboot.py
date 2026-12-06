"""lavender: write the file systems out before the USB reboot commands (patch 1283).

"lv:fastboot" and "lv:reset" pulled PS_HOLD at once: whatever the file systems still held in memory was lost, and
an SQLite database written at that moment came back corrupt. ProactiveSupport's error handler then deletes it and
exits the process: SpringBoard exited with status 1 at the first unlock of the next boot (black screen, spinner,
lock screen; run sb1: -[_PASSqliteDefaultErrorHandler _handle_SQLITE_CORRUPT:onError:db:] -> exit).
Now both commands first run sync_internal() (every mount, MNT_WAIT, the kernel's own 5 s limit) and flush the
eMMC write cache (the card lock only if it is free: a hung driver does not block the reboot).
lv_reboot_sync=0 restores the plain reset. "lv:sync" runs the same write-out without a reset (its timing line gets out).

usage: python mk_cleanreboot.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/bsd/dev/sweet_ufs.c', [(
    '''/* One raw 512-byte sector into the start of the bounce buffer (GPT). */''',
    '''/* lavender (mk_cleanreboot.py): the card's write cache out before a reset; skipped if the driver is busy */
int sweet_ufs_flush(void);
int
sweet_ufs_flush(void)
{
	if (!su.writable || !lck_mtx_try_lock(&sweet_ufs_lock)) {
		return EBUSY;
	}
	int error = ufs_sync_cache();
	lck_mtx_unlock(&sweet_ufs_lock);
	return error;
}

/* One raw 512-byte sector into the start of the bounce buffer (GPT). */''')])

patch(f'{tree}/bsd/dev/sweet_usb.c', [(
    '''extern uint32_t sweet_log_copy(uint64_t *pos, char *out, uint32_t max);''',
    '''extern uint32_t sweet_log_copy(uint64_t *pos, char *out, uint32_t max);
extern int sync_internal(void);                 /* bsd/vfs/vfs_syscalls.c (mk_cleanreboot.py) */
extern int sweet_ufs_flush(void);               /* sweet_ufs.c */

/* lavender (mk_cleanreboot.py): the file systems and the card cache out before a USB-commanded reset */
static void
ud_reboot_sync(const char *why)
{
	int on = 1;
	(void)PE_parse_boot_argn("lv_reboot_sync", &on, sizeof(on));
	if (!on) {
		return;
	}
	uint64_t t0 = mach_absolute_time(), t1, t2, ns1, ns2;
	(void)sync_internal();
	t1 = mach_absolute_time();
	int f = sweet_ufs_flush();
	t2 = mach_absolute_time();
	absolutetime_to_nanoseconds(t1 - t0, &ns1);
	absolutetime_to_nanoseconds(t2 - t1, &ns2);
	printf("LV USB: %s: file systems synced in %llu ms, card cache flush %d in %llu ms\\n", why, ns1 / 1000000,
	    f, ns2 / 1000000);
}'''), (
    '''		printf("LV USB: reset requested by the host\\n");
		ud_system_reset();''',
    '''		printf("LV USB: reset requested by the host\\n");
		ud_reboot_sync("lv:reset");
		ud_system_reset();'''), (
    '''	} else if (strcmp(cmd, "lv:fastboot") == 0) {
		ud_reboot_bootloader();''',
    '''	} else if (strcmp(cmd, "lv:fastboot") == 0) {
		ud_reboot_sync("lv:fastboot");
		ud_reboot_bootloader();
	} else if (strcmp(cmd, "lv:sync") == 0) {
		ud_reboot_sync("lv:sync (no reset)");  /* the same write-out, its log line can still go out */''')])
print('ok')
