"""lavender mixed granule: every process gets a 4 KiB shadow; outside lv_mix_tasks its threads use Silver only as
overflow, while the Gold cluster's run queue is long (patch 1248).

Runs wb2 / se0 (2026-12-03): in the first minute after boot the four Gold cores are 100 % busy and the Silver cores
idle (sum 25 %); widget extensions (LockScreenPeople, PhotosReliveWidget, ScreenTimeWidget) do not get through dyld
in the ~8 s before "extension check-in timeout" kills them. se1 (lv_mix_tasks=*: every process listed, so its
utility / background threads prefer Silver): no kill, slow home 59.4 fps at 221 % Gold CPU against 56.6 at 369 %, but
the app-open script got 498 late frames against 140 (work the UI waits on ran on the A53s).

Now: a process outside the list gets an "auto" shadow at exec (lv_mix_auto=1). Its threads never prefer the E
cluster; the scheduler's gate lets them onto a 4 KiB CPU (Edge's own migration at enqueue, steal, staying there) only
in the default / utility / background buckets and only while the P cluster's load average for the thread's bucket
(threads queued or running at that bucket or above, per CPU; 24.8 fixed point) is at least lv_mix_load (default 256 =
one per Gold core; 0 = never). The seven listed daemons are as before.
Verify line: "LVMIX auto: N auto shadows, onto E allowed A, refused R".

usage: python mk_mixauto.py XNU_TREE   (after mk_mixdefault.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(S, '''	uint32_t broken;                /* no memory / a looping fault: its threads leave E */
''', '''	uint32_t broken;                /* no memory / a looping fault: its threads leave E */
	uint32_t autosh;                /* (mk_mixauto.py) not in lv_mix_tasks: on E only as overflow */
''')
patch(S, '''static uint64_t lvm_tset = 0x7F;''', '''/* (mk_mixauto.py) */
uint32_t lv_mix_auto = 1;               /* lv_mix_auto: 1 = a process outside lv_mix_tasks gets a shadow too (overflow only) */
uint32_t lv_mix_load = 256;             /* lv_mix_load: P load average (24.8) from which its threads may use E; 0 never */
uint64_t lv_mix_ovf_yes, lv_mix_ovf_no;
static uint32_t lvm_auto_n;

static uint64_t lvm_tset = 0x7F;''')
patch(S, '''	    pmap->lv_sh != NULL || !lvm_task_listed(name, len)) {
		return;
	}
	pmap_paddr_t root = lvm_take_wait();
''', '''	    pmap->lv_sh != NULL) {
		return;
	}
	bool listed = lvm_task_listed(name, len);
	if (!listed && lv_mix_auto == 0) {
		return;
	}
	pmap_paddr_t root = lvm_take_wait();
''')
patch(S, '''	sh->root = root;
	unsigned n = len < sizeof(sh->name) - 1 ? len : (unsigned)sizeof(sh->name) - 1;
''', '''	sh->root = root;
	sh->autosh = !listed;           /* (mk_mixauto.py) */
	unsigned n = len < sizeof(sh->name) - 1 ? len : (unsigned)sizeof(sh->name) - 1;
''')
patch(S, '''	uint32_t total = ++lvm_ush_total;
	lvm_unlock(&lvm_ush_lock, s);
''', '''	uint32_t total = ++lvm_ush_total;
	if (!listed) {
		lvm_auto_n++;
	}
	lvm_unlock(&lvm_ush_lock, s);
''')
patch(S, '''	if (total <= 32) {
		printf("LVMIX user: %s has a 4 KiB shadow''', '''	if (total <= 32 && listed) {
		printf("LVMIX user: %s has a 4 KiB shadow''')
patch(S, '''	struct lvm_ush *sh = os_atomic_load(&map->pmap->lv_sh, relaxed);
	return sh != NULL && sh->broken == 0;
}
''', '''	struct lvm_ush *sh = os_atomic_load(&map->pmap->lv_sh, relaxed);
	return sh != NULL && sh->broken == 0 && sh->autosh == 0;
}

/* (mk_mixauto.py) the thread's process has a shadow made for overflow only */
bool pmap_shadow_thread_auto(thread_t th);
bool
pmap_shadow_thread_auto(thread_t th)
{
	vm_map_t map = th->map;

	if (map == kernel_map || map == VM_MAP_NULL || map->pmap == PMAP_NULL) {
		return false;
	}
	struct lvm_ush *sh = os_atomic_load(&map->pmap->lv_sh, relaxed);
	return sh != NULL && sh->broken == 0 && sh->autosh != 0;
}
''')
patch(S, '''	    bad, first, os_atomic_load(&lvm_pool_n, relaxed));
}
#endif /* TOPAZ_MIXED */
''', '''	    bad, first, os_atomic_load(&lvm_pool_n, relaxed));
	if (lv_mix_auto != 0) {
		/* (mk_mixauto.py) */
		printf("LVMIX auto: %u auto shadows made, onto E allowed %llu, refused %llu (lv_mix_load %u)\\n", lvm_auto_n,
		    lv_mix_ovf_yes, lv_mix_ovf_no, lv_mix_load);
	}
}
#endif /* TOPAZ_MIXED */
''')
patch(S, '''		(void)PE_parse_boot_argn("lv_mix_tset", &lvm_tset, sizeof(lvm_tset));
''', '''		(void)PE_parse_boot_argn("lv_mix_tset", &lvm_tset, sizeof(lvm_tset));
		(void)PE_parse_boot_argn("lv_mix_auto", &lv_mix_auto, sizeof(lv_mix_auto));   /* (mk_mixauto.py) */
		(void)PE_parse_boot_argn("lv_mix_load", &lv_mix_load, sizeof(lv_mix_load));
''')

C = f'{tree}/osfmk/kern/sched_clutch.c'
patch(C, '''static inline bool
lv_mix_blocked(processor_set_t pset, thread_t thread)
{
	return lv_mix_pset_4k(pset) && thread->map != kernel_map && !pmap_shadow_thread_ok(thread);  /* (mk_mixuser.py) */
}
''', '''/*
 * lavender (mk_mixauto.py): a thread of a process outside lv_mix_tasks (an "auto" shadow) may use a 4 KiB CPU only as
 * overflow: default / utility / background bucket, and the P cluster's load average for that bucket (threads queued
 * or running at it or above, per CPU, 24.8) at lv_mix_load or more.
 */
extern bool pmap_shadow_thread_auto(thread_t th);
extern uint32_t lv_mix_load;
extern uint64_t lv_mix_ovf_yes, lv_mix_ovf_no;

static inline bool
lv_mix_overflow(thread_t thread)
{
	sched_bucket_t b = thread->th_sched_bucket;

	if (lv_mix_load == 0 || lv_mix_e_cluster < 0 || b < TH_BUCKET_SHARE_DF || b >= TH_BUCKET_SCHED_MAX ||
	    !pmap_shadow_thread_auto(thread)) {
		return false;
	}
	processor_set_t p = pset_array[lv_mix_e_cluster == 0 ? 1 : 0];  /* two clusters: the other one is P */
	if (p == PROCESSOR_SET_NULL || os_atomic_load(&p->pset_load_average[b], relaxed) < lv_mix_load) {
		lv_mix_ovf_no++;
		return false;
	}
	lv_mix_ovf_yes++;
	return true;
}

static inline bool
lv_mix_blocked(processor_set_t pset, thread_t thread)
{
	return lv_mix_pset_4k(pset) && thread->map != kernel_map && !pmap_shadow_thread_ok(thread) &&  /* (mk_mixuser.py) */
	       !lv_mix_overflow(thread);
}
''')
print('ok')
