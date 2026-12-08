"""lavender: the profiler tells waiting from starving (patch 1317).

sweetprof samples only threads that are on a CPU. A thread that is ready to run but has no CPU (all cores
busy at boot) and a thread that sleeps on a lock or on I/O both look the same: no samples. This adds,
per thread of the profiled process, for the sampling window:
  SPR name tid T run R cpu C queue Q ms pri B/S qos N name
R = runnable time (on a CPU or ready), C = time on a CPU, Q = R - C = ready but without a CPU,
B/S = base / scheduled priority, N = effective QoS; and a total line "SPR name all ...".
Everything else of the window (window - R) is sleeping (lock, IPC, I/O).

No boot-arg: it is part of sweetprof output.

usage: python mk_profrun.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/osfmk/kern/exception.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''void
lv_prof_run(const char *name, task_t task, uint32_t us, uint32_t secs)
{''', '''/* lavender (xnu/src/mk_profrun.py): runnable vs on-CPU time per thread over the window */
#include <kern/recount.h>
#include <kern/timer.h>
#define LVR_N 64
static struct {
	uint64_t tid, run, cpu;
} lvr_base[LVR_N];
static int lvr_n;

static void
lvr_times(thread_t thread, uint64_t *run, uint64_t *cpu)
{
	struct recount_times_mach t = recount_thread_times(thread);
	*run = timer_grab(&thread->runnable_timer);
	*cpu = t.rtm_user + t.rtm_system;
}

static uint64_t
lvr_ms(uint64_t mach)
{
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach, &ns);
	return ns / NSEC_PER_MSEC;
}

static void
lvr_start(task_t task)
{
	thread_t thread;
	lvr_n = 0;
	task_lock(task);
	queue_iterate(&task->threads, thread, thread_t, task_threads) {
		if (lvr_n < LVR_N) {
			lvr_base[lvr_n].tid = thread_tid(thread);
			lvr_times(thread, &lvr_base[lvr_n].run, &lvr_base[lvr_n].cpu);
			lvr_n++;
		}
	}
	task_unlock(task);
}

static void
lvr_end(const char *name, task_t task, uint64_t window)
{
	thread_t thread;
	uint64_t trun = 0, tcpu = 0;
	int nt = 0;
	char tn[64];
	task_lock(task);
	queue_iterate(&task->threads, thread, thread_t, task_threads) {
		uint64_t tid = thread_tid(thread), run, cpu, r0 = 0, c0 = 0;
		lvr_times(thread, &run, &cpu);
		for (int i = 0; i < lvr_n; i++) {
			if (lvr_base[i].tid == tid) {
				r0 = lvr_base[i].run;
				c0 = lvr_base[i].cpu;
			}
		}
		run = run > r0 ? run - r0 : 0;
		cpu = cpu > c0 ? cpu - c0 : 0;
		trun += run;
		tcpu += cpu;
		nt++;
		if (lvr_ms(run) >= 50) {
			tn[0] = 0;
			thread_get_thread_name(thread, tn);
			printf("SPR %s tid %llu run %llu cpu %llu queue %llu ms pri %d/%d qos %d %s\\n", name, tid,
			    lvr_ms(run), lvr_ms(cpu), lvr_ms(run > cpu ? run - cpu : 0), thread->base_pri,
			    thread->sched_pri, thread->effective_policy.thep_qos, tn[0] ? tn : "-");
		}
	}
	task_unlock(task);
	printf("SPR %s all %d threads window %llu run %llu cpu %llu queue %llu ms\\n", name, nt, lvr_ms(window),
	    lvr_ms(trun), lvr_ms(tcpu), lvr_ms(trun > tcpu ? trun - tcpu : 0));
}

void
lv_prof_run(const char *name, task_t task, uint32_t us, uint32_t secs)
{''')

rep('''	clock_interval_to_deadline(secs, NSEC_PER_SEC, &end);
	printf("SPF %s: sampling every %u us for %u s\\n", name, us, secs);''', '''	clock_interval_to_deadline(secs, NSEC_PER_SEC, &end);
	printf("SPF %s: sampling every %u us for %u s\\n", name, us, secs);
	uint64_t lvr_t0 = mach_absolute_time();
	lvr_start(task);''')

rep('''	lvp_task = TASK_NULL;
	uint32_t n = lvp_n < LVP_N ? lvp_n : LVP_N, nu = 0, nk = 0;''', '''	lvp_task = TASK_NULL;
	lvr_end(name, task, mach_absolute_time() - lvr_t0);
	uint32_t n = lvp_n < LVP_N ? lvp_n : LVP_N, nu = 0, nk = 0;''')

open(path, 'w', newline='\n').write(s)
print('ok')
