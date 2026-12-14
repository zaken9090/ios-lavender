r"""lavender: a crash line names the file each code address is in (patch 1444).

The CRASH lines gave pc, lr and the frame chain as bare addresses; an address outside the dyld shared cache (a
dylib or plug-in bundle loaded at run time) could not be symbolicated without knowing what was loaded where. Now,
after the bt line, each of pc, lr and the frames that is in a file mapping gets a line
"CRASH <name> img <addr> <path> +<offset in the file>", as proc_pidregionpathinfo finds it (consecutive addresses in
the same file share one line's path). The shared cache's addresses are left out (the slide line covers them).

usage: python mk_crashimg.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, s.count(old), old[:80])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(f'{tree}/bsd/kern/proc_info.c', [('''int
proc_pidregionpathinfo2(proc_t p, uint64_t arg, user_addr_t buffer, __unused uint32_t buffersize, int32_t *retval)''',
'''/*
 * lavender (mk_crashimg.py): the file the address is mapped from (for the CRASH lines): its path and the address's
 * offset in the file. 0 when the address is in no file mapping or in the shared cache.
 */
int lv_crash_img(task_t task, uint64_t addr, char *path, int len, uint64_t *off);
int
lv_crash_img(task_t task, uint64_t addr, char *path, int len, uint64_t *off)
{
	struct proc_regioninfo_internal ri;
	uintptr_t vnodeaddr = 0;
	uint32_t vnodeid = 0;
	int found = 0;

	bzero(&ri, sizeof(ri));
	if (fill_procregioninfo(task, addr, &ri, &vnodeaddr, &vnodeid) == 0 || vnodeaddr == 0 ||
	    ri.pri_address > addr || addr - ri.pri_address >= ri.pri_size) {
		return 0;
	}
	vnode_t vp = (vnode_t)vnodeaddr;
	if (vnode_getwithvid(vp, vnodeid) == 0) {
		int count = len;
		path[0] = 0;
		bool dsc = false;
		if (vn_getpath(vp, path, &count) == 0) {
			path[len - 1] = 0;
			for (const char *q = path; *q != 0 && !dsc; q++) {
				dsc = strncmp(q, "dyld_shared_cache", 17) == 0;
			}
		}
		if (path[0] != 0 && !dsc) {
			*off = addr - ri.pri_address + ri.pri_offset;
			found = 1;
		}
		vnode_put(vp);
	}
	return found;
}

int
proc_pidregionpathinfo2(proc_t p, uint64_t arg, user_addr_t buffer, __unused uint32_t buffersize, int32_t *retval)''')])

patch(f'{tree}/osfmk/kern/exception.c', [('''	printf("%s\\n", line);

	if (sig == 11 || sig == 10) {
		/* lavender (mk_crashregs.py): the general registers, four a line */''', '''	printf("%s\\n", line);

	{
		/* lavender (mk_crashimg.py): the files of pc, lr and the frames (not the shared cache's) */
		extern int lv_crash_img(task_t task, uint64_t addr, char *path, int len, uint64_t *off);
		uint64_t addrs[12];
		int na = 0;
		addrs[na++] = get_saved_state_pc(ss);
		addrs[na++] = get_saved_state_lr(ss);
		uint64_t f2 = get_saved_state_fp(ss);
		for (int i = 0; i < 10 && f2 != 0 && (f2 & 7) == 0; i++) {
			uint64_t frame[2];
			if (copyin((user_addr_t)f2, frame, sizeof(frame)) != 0) {
				break;
			}
			addrs[na++] = frame[1];
			if (frame[0] <= f2) {
				break;
			}
			f2 = frame[0];
		}
		static char ipath[256], last[256];
		last[0] = 0;
		for (int i = 0; i < na; i++) {
			uint64_t off = 0;
			if (lv_crash_img(task, addrs[i], ipath, (int)sizeof(ipath), &off) == 0) {
				continue;
			}
			bool same = strcmp(ipath, last) == 0;
			printf("CRASH %s img 0x%llx %s +0x%llx\\n", name, addrs[i], same ? "\\"" : ipath, off);
			strlcpy(last, ipath, sizeof(last));
		}
	}

	if (sig == 11 || sig == 10) {
		/* lavender (mk_crashregs.py): the general registers, four a line */''')])
