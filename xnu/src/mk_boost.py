"""lavender: the lock-screen wallpaper processes get a priority floor during boot (patch 1318).

At boot all 8 cores are busy for ~40 s with ~40-150 threads ready to run (LVM "run"). PosterBoard and its
poster extensions run at the default priority (31; utility 20), like most of the daemons that start with
them. The sweetprof run-queue numbers (patch 1317, run pr1p) for PosterBoard over its first 14 s:
runnable 11.6 s, on a CPU 3.1 s, ready but without a CPU 8.6 s. The black lock-screen wallpaper after boot
waits for exactly this work (store walk, extension descriptors, CollectionsPoster decode).
The iOS 16.7.16 kernelcache of the iPhone X uses the same AMP scheduler; the user-space priorities are the
same files. What the phone lacks is the A11's faster cores and AppleT8015CLPC, which steers thread groups.

A/B (runs bo0*/bo1*, PosterBoard,CollectionsPoster at 37): PosterBoard -> CollectionsPoster exec 10/11/17 s
without, 8/8/7 s with; the first lit wallpaper frame 5.3-6.2 s after display on with it, none before the
display went off (~8 s) without it.

For the first lv_boost_s seconds after kernel start, threads of the processes matched by lv_boost get a base
priority of at least lv_boost_pri (thread_recompute_priority; QoS, clamps and max_priority still apply on
top). Sync IPC and locks they wait on are pushed by the normal turnstile inheritance. When the window ends
a thread call recomputes their priorities, so nothing changes after boot.

boot-args:
  lv_boost=PART,PART   processes whose name contains a PART (default "Poster": PosterBoard and all poster
                       extensions - CollectionsPoster, GradientPosterExtension, ...); lv_boost=0 turns it off
  lv_boost_s=S         window in seconds after kernel start (default 60)
  lv_boost_pri=P       priority floor (default 37, user-initiated)

usage: python mk_boost.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/osfmk/kern/thread_policy.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''extern boolean_t vps_dynamic_priority_enabled;

void
thread_recompute_priority(''', '''extern boolean_t vps_dynamic_priority_enabled;

/* lavender (xnu/src/mk_boost.py): priority floor for the wallpaper processes during boot */
#include <kern/startup.h>
#include <kern/thread_call.h>
TUNABLE_STR(lv_boost_names, 96, "lv_boost", "Poster");
TUNABLE(uint32_t, lv_boost_s, "lv_boost_s", 60);
TUNABLE(uint32_t, lv_boost_pri, "lv_boost_pri", 37);
static uint64_t lv_boost_until;
static integer_t lv_boost_floor;
static thread_call_t lv_boost_call;
extern char *proc_best_name(struct proc *p);
extern queue_head_t tasks;
extern lck_mtx_t tasks_threads_lock;

static int
lv_boost_task(task_t task)
{
	struct proc *p = get_bsdtask_info(task);
	const char *nm, *l = lv_boost_names;
	size_t n;

	if (task == kernel_task || p == NULL || (nm = proc_best_name(p)) == NULL) {
		return 0;
	}
	n = strlen(nm);
	while (*l) {
		const char *e = l;
		while (*e && *e != ',') {
			e++;
		}
		/* an entry matches when it is part of the name: "Poster" = PosterBoard and every poster extension */
		size_t k = (size_t)(e - l);
		for (size_t i = 0; k != 0 && i + k <= n; i++) {
			if (strncmp(nm + i, l, k) == 0) {
				return 1;
			}
		}
		l = *e ? e + 1 : e;
	}
	return 0;
}

static int
lv_boost_thread(thread_t thread)
{
	return lv_boost_until != 0 && mach_absolute_time() < lv_boost_until &&
	       lv_boost_task(get_threadtask(thread));
}

static void
lv_boost_end(__unused thread_call_param_t p0, __unused thread_call_param_t p1)
{
	task_t task;
	thread_t thread;
	int nt = 0, nth = 0;

	lv_boost_until = 1;     /* window over: lv_boost_thread() answers 0 from now on */
	lck_mtx_lock(&tasks_threads_lock);
	queue_iterate(&tasks, task, task_t, tasks) {
		if (!lv_boost_task(task)) {
			continue;
		}
		nt++;
		task_lock(task);
		queue_iterate(&task->threads, thread, thread_t, task_threads) {
			spl_t s = splsched();
			thread_lock(thread);
			thread_recompute_priority(thread);
			thread_unlock(thread);
			splx(s);
			nth++;
		}
		task_unlock(task);
	}
	lck_mtx_unlock(&tasks_threads_lock);
	printf("LV BOOST end: %d threads of %d processes back to their own priority\\n", nth, nt);
}

static void
lv_boost_init(void)
{
	uint64_t win;

	if (lv_boost_names[0] == 0 || strcmp(lv_boost_names, "0") == 0 || lv_boost_s == 0) {
		printf("LV BOOST off\\n");
		return;
	}
	lv_boost_floor = (integer_t)MIN(lv_boost_pri, MAXPRI_USER);
	nanoseconds_to_absolutetime((uint64_t)lv_boost_s * NSEC_PER_SEC, &win);
	lv_boost_until = mach_absolute_time() + win;
	lv_boost_call = thread_call_allocate_with_options(lv_boost_end, NULL, THREAD_CALL_PRIORITY_KERNEL, 0);
	thread_call_enter_delayed(lv_boost_call, lv_boost_until);
	printf("LV BOOST %s: priority >= %u for %u s\\n", lv_boost_names, lv_boost_pri, lv_boost_s);
}
STARTUP(LOCKDOWN, STARTUP_RANK_MIDDLE, lv_boost_init);

void
thread_recompute_priority(''')

rep('''	priority = MAX(priority, thread->user_promotion_basepri);

	/*
	 * Clamp priority back into the allowed range for this task.''', '''	if (priority < lv_boost_floor && lv_boost_thread(thread)) {
		priority = lv_boost_floor;
	}

	priority = MAX(priority, thread->user_promotion_basepri);

	/*
	 * Clamp priority back into the allowed range for this task.''')

open(path, 'w', newline='\n').write(s)
print('ok')
