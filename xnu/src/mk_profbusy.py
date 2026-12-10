r"""lavender: the profiler takes the busy one of several processes with the same name (patch 1373).

sweetprof=NAME took the first process of that name. All of WebKit's processes (content, networking, GPU) have
the same sixteen characters, "com.apple.WebKit", and a page left from before stays as a sleeping content
process: on 2026-12-11 the profiler sat 90 s on one that never ran (0 samples) while the user's speed test ran
in another.

sweetprof_busy=N: after sweetprof_first seconds, look once a second at every process of that name and take the
first one that used N % of a core or more in that second (up to sweetprof_wait seconds). 0 (default): as before.

usage: python mk_profbusy.py XNU_TREE   (after mk_logoblpre.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/dev/sweet_sample.c'
s = open(p, newline='').read()
NL = chr(92) + 'n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''static void
lv_prof_thread(__unused void *arg, __unused wait_result_t wr)
{
''', '''/* lavender (mk_profbusy.py): of the processes with that name, the one that is busy */
static struct { int pid; uint64_t last; } lv_busy[32];
static uint64_t lv_busy_need;           /* ns of CPU in a round */
static int lv_busy_pid;

static int
lv_prof_busy(proc_t p, __unused void *arg)
{
	char name[32];
	int pid = proc_pid(p), slot = -1;
	task_t task = proc_task(p);
	uint64_t t = 0;

	proc_name(pid, name, sizeof(name));
	if (lv_prof_task != TASK_NULL || task == TASK_NULL || strcmp(name, lv_prof_name) != 0) {
		return PROC_RETURNED;
	}
	absolutetime_to_nanoseconds(get_task_cpu_time(task), &t);
	for (int i = 0; i < 32; i++) {
		if (lv_busy[i].pid == pid) {
			slot = i;
			break;
		}
		if (slot < 0 && lv_busy[i].pid == 0) {
			slot = i;
		}
	}
	if (slot < 0) {
		return PROC_RETURNED;
	}
	if (lv_busy[slot].pid == pid && t >= lv_busy[slot].last + lv_busy_need) {
		lv_prof_task = task;
		task_reference(lv_prof_task);
		lv_busy_pid = pid;
	}
	lv_busy[slot].pid = pid;
	lv_busy[slot].last = t;
	return PROC_RETURNED;
}

static void
lv_prof_thread(__unused void *arg, __unused wait_result_t wr)
{
''')
sub('''	uint32_t waits = 120, waited = 0;
	PE_parse_boot_argn("sweetprof_wait", &waits, sizeof(waits));
	for (;;) {
		proc_iterate(PROC_ALLPROCLIST, lv_prof_find, NULL, NULL, NULL);
''', '''	uint32_t waits = 120, waited = 0, busy = 0;
	PE_parse_boot_argn("sweetprof_wait", &waits, sizeof(waits));
	PE_parse_boot_argn("sweetprof_busy", &busy, sizeof(busy));
	lv_busy_need = (uint64_t)busy * 10000000ull;
	while (busy != 0 && lv_prof_task == TASK_NULL && waited < waits * 1000) {
		proc_iterate(PROC_ALLPROCLIST, lv_prof_busy, NULL, NULL, NULL);
		if (lv_prof_task != TASK_NULL) {
			printf("SPF %s: process %d is busy, after %u ms@NL@", lv_prof_name, lv_busy_pid, waited);
			break;
		}
		(void)tsleep(&chan, PZERO, "lvprofb", hz);
		waited += 1000;
	}
	for (; busy == 0;) {
		proc_iterate(PROC_ALLPROCLIST, lv_prof_find, NULL, NULL, NULL);
'''.replace('@NL@', NL))
open(p, 'w', newline='').write(s)
print('ok')
