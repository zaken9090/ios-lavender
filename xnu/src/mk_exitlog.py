"""lavender: why does a daemon end? (patch 1230)

The console shows "exec NAME" for every start, and CRASH lines for crashes, but nothing when a process just exits
(launchd then starts it again: fairplayd.H2 22 times a run, lskdd every second). For the processes in boot-arg
lv_exitlog (comma list), proc_prepareexit now prints
  EXIT name[pid] status 0x... reason ns N code 0x...
and, through sweet_crash_log (same format as a crash: user registers, frame-pointer backtrace, shared cache slide and
main binary header), where the exiting thread was. Found because locationd waits for fairplayd.H2 (CLMescalSigner),
so the Planetarium poster (AegirPoster) never gets its location (METAL-PLAN).

usage: python mk_exitlog.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/kern/kern_exit.c'
s = open(p, newline='').read()
NL = '\\n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	if (p->p_crash_behavior != 0 || p == initproc) {
		proc_handle_critical_exit(p, rv);
	}
''', '''	if (p->p_crash_behavior != 0 || p == initproc) {
		proc_handle_critical_exit(p, rv);
	}
#if defined(ARM64_BOARD_CONFIG_SWEET)
	{
		/* lavender (mk_exitlog.py): EXIT lines for the processes in boot-arg lv_exitlog */
		static char lv_exitlog[128];
		static int lv_exitlog_read;
		if (!lv_exitlog_read) {
			lv_exitlog_read = 1;
			if (!PE_parse_boot_argn("lv_exitlog", lv_exitlog, sizeof(lv_exitlog))) {
				lv_exitlog[0] = 0;
			}
		}
		size_t nl = strlen(p->p_comm);
		bool want = false;
		for (const char *t = lv_exitlog; *t != 0 && nl > 0;) {
			const char *end = strchr(t, ',');
			size_t tl = end != NULL ? (size_t)(end - t) : strlen(t);
			if (tl == nl && strncmp(t, p->p_comm, nl) == 0) {
				want = true;
				break;
			}
			if (end == NULL) {
				break;
			}
			t = end + 1;
		}
		if (want) {
			uint32_t ns = 0;
			uint64_t rcode = 0;
			if (PROC_HAS_EXITREASON(p)) {
				ns = p->p_exit_reason->osr_namespace;
				rcode = p->p_exit_reason->osr_code;
			}
			printf("EXIT %s[%d] status 0x%x reason ns %u code 0x%llx''' + NL + '''", p->p_comm, proc_getpid(p), rv, ns, rcode);
			if (p == current_proc()) {
				extern void sweet_crash_log(const char *, int, int, uint64_t, uint64_t);
				sweet_crash_log(p->p_comm, proc_getpid(p), WTERMSIG(rv), 0, 0);
			}
		}
	}
#endif
''')
open(p, 'w', newline='\n').write(s)
print('ok')
