"""lavender: the profiler waits for its process to appear (patch 1316).

sweetprof=NAME looked for NAME once, sweetprof_first seconds after boot, and printed "no such
process" when it was not there yet. Processes that start at a different second every boot (PosterBoard
at ~20 +- 2 s) could not be caught from their start.

Now it looks every 50 ms after sweetprof_first, for up to sweetprof_wait seconds (default 120), and
starts sampling as soon as NAME exists ("SPF NAME: found after N ms").

usage: python mk_profwait.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_sample.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''	(void)tsleep(&chan, PZERO, "lvprof", (int)first * hz);
	proc_iterate(PROC_ALLPROCLIST, lv_prof_find, NULL, NULL, NULL);
	if (lv_prof_task == TASK_NULL) {''', '''	(void)tsleep(&chan, PZERO, "lvprof", (int)first * hz);
	/* lavender (xnu/src/mk_profwait.py): wait for the process, every 50 ms, up to sweetprof_wait s */
	uint32_t waits = 120, waited = 0;
	PE_parse_boot_argn("sweetprof_wait", &waits, sizeof(waits));
	for (;;) {
		proc_iterate(PROC_ALLPROCLIST, lv_prof_find, NULL, NULL, NULL);
		if (lv_prof_task != TASK_NULL || waited >= waits * 1000) {
			break;
		}
		(void)tsleep(&chan, PZERO, "lvprofw", hz / 20 ? hz / 20 : 1);
		waited += 50;
	}
	if (lv_prof_task != TASK_NULL && waited) {
		printf("SPF %s: found after %u ms\\n", lv_prof_name, waited);
	}
	if (lv_prof_task == TASK_NULL) {''')

open(path, 'w', newline='\n').write(s)
print('ok')
