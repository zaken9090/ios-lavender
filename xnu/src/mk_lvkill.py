"""lavender: lv:kill NAME over USB (patch 1257, diagnostics).

The heavy GPU mode (twice the GPU work a frame for the whole session) comes with the poster extensions
(GradientPosterExtension, CollectionsPoster, PhotosPosterProvider) starting after the UI is in use. To tell
whether a live process causes it, "lv:kill NAME" sends SIGKILL to every process whose name (p_comm) is NAME;
launchd starts the services again on demand. A line "LV USB: lv:kill NAME: N killed".
Diagnostics only: never part of a fix (no iOS service is to be switched off).

usage: python mk_lvkill.py XNU_TREE   (after mk_gpuwho.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


U = f'{tree}/bsd/dev/sweet_usb.c'
patch(U, '''#include <sys/msgbuf.h>
''', '''#include <sys/msgbuf.h>
#include <sys/proc_internal.h>             /* lavender (mk_lvkill.py) */
#include <sys/signalvar.h>

/* lavender (mk_lvkill.py): lv:kill NAME - SIGKILL to every process of that name (diagnostics) */
static int
lv_kill_one(proc_t p, void *arg)
{
	const char *name = arg;
	char comm[MAXCOMLEN + 1];

	proc_name(proc_pid(p), comm, sizeof(comm));
	if (proc_pid(p) > 1 && strncmp(comm, name, MAXCOMLEN) == 0) {
		psignal(p, SIGKILL);
		printf("LV USB: lv:kill %s: pid %d\\n", name, proc_pid(p));
	}
	return PROC_RETURNED;
}
''')
patch(U, '''	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
		ud_hold(cmd + 8);
''', '''	} else if (strncmp(cmd, "lv:kill ", 8) == 0 && cmd[8] != 0) {
		char name[MAXCOMLEN + 1];
		strlcpy(name, cmd + 8, sizeof(name));
		proc_iterate(PROC_ALLPROCLIST, lv_kill_one, name, NULL, NULL);     /* (mk_lvkill.py) */
	} else if (strncmp(cmd, "lv:hold ", 8) == 0) {
		ud_hold(cmd + 8);
''')
print('ok')
