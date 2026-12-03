"""lavender mixed granule: an idle Silver core takes a thread that has really waited for a Gold core (patch 1249).

1248 let "auto" shadowed processes onto Silver while the Gold cluster's load average was high. Runs ao_a1 / ao_d1
(app-open script right after boot): widgets survive, but the opening animations run at ~30 fps (about 500 late frames
against 140): with the load high, default-priority threads the UI waits on were placed on the A53s at once. Two
minutes after boot (ao_f1) the same kernel is as smooth as without Silver.

Now the measure is the thread's own wait: lv_mix_starve=N (ms, default 4; 0 off). A Gold core picking its next thread
looks at the top default / utility / background thread of its cluster's run queue; if that thread belongs to an auto
shadowed process and has been runnable for N ms, it signals one idle Silver core, which takes the thread (thread->
lv_on_e: it may stay on the 4 KiB CPU until it is next made runnable, then it queues for Gold again). lv_mix_load
(1248's load-average overflow) stays as a boot-arg, default now 0 = off.
Verify line: "LVMIX auto: ... starved threads taken N (signals S)".

usage: python mk_mixstarve.py XNU_TREE   (after mk_mixauto.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


T = f'{tree}/osfmk/kern/thread.h'
patch(T, '''	uint64_t                last_made_runnable_time;        /* time when thread was unblocked or preempted */
''', '''	uint64_t                last_made_runnable_time;        /* time when thread was unblocked or preempted */
#if defined(TOPAZ_MIXED)
	uint8_t                 lv_on_e;                /* lavender (mk_mixstarve.py): taken by a 4 KiB CPU after waiting for P */
#endif
''')

S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(S, '''uint32_t lv_mix_load = 256;             /* lv_mix_load: P load average (24.8) from which its threads may use E; 0 never */
''', '''uint32_t lv_mix_load = 0;               /* lv_mix_load: P load average (24.8) from which its threads may use E; 0 never (mk_mixstarve.py) */
uint64_t lv_mix_starve_n, lv_mix_starve_sig;    /* (mk_mixstarve.py) threads taken by E after waiting, signals to idle E CPUs */
''')
patch(S, '''		printf("LVMIX auto: %u auto shadows made, onto E allowed %llu, refused %llu (lv_mix_load %u)\\n", lvm_auto_n,
		    lv_mix_ovf_yes, lv_mix_ovf_no, lv_mix_load);
''', '''		printf("LVMIX auto: %u auto shadows made, starved threads taken %llu (signals %llu), load overflow allowed %llu, "
		    "refused %llu (lv_mix_load %u)\\n", lvm_auto_n, lv_mix_starve_n, lv_mix_starve_sig, lv_mix_ovf_yes,
		    lv_mix_ovf_no, lv_mix_load);
''')

C = f'{tree}/osfmk/kern/sched_clutch.c'
patch(C, '''static inline bool
lv_mix_blocked(processor_set_t pset, thread_t thread)
{
	return lv_mix_pset_4k(pset) && thread->map != kernel_map && !pmap_shadow_thread_ok(thread) &&  /* (mk_mixuser.py) */
	       !lv_mix_overflow(thread);
}
''', '''static inline bool
lv_mix_blocked(processor_set_t pset, thread_t thread)
{
	return lv_mix_pset_4k(pset) && thread->map != kernel_map && !pmap_shadow_thread_ok(thread) &&  /* (mk_mixuser.py) */
	       !(thread->lv_on_e != 0 && pmap_shadow_thread_auto(thread)) &&                            /* (mk_mixstarve.py) */
	       !lv_mix_overflow(thread);
}

/* lavender (mk_mixstarve.py) */
extern uint64_t lv_mix_starve_n, lv_mix_starve_sig;
static uint32_t lv_mix_starving;        /* a P run queue holds a thread an idle 4 KiB CPU may take */
static uint64_t lv_starve_abs;          /* lv_mix_starve in absolute time; 0 = off */
static uint64_t lv_starve_last;
static int lv_starve_init;
''')
patch(C, '''static thread_t
sched_edge_choose_thread(
	processor_t      processor,
	int              priority,
	__unused ast_t            reason)
{
''', '''#if defined(TOPAZ_MIXED)
/*
 * lavender (mk_mixstarve.py): pset (a P cluster) is locked. The top default / utility / background thread of its run
 * queue, if it belongs to an auto shadowed process and has been runnable for lv_mix_starve.
 */
static thread_t
lv_mix_starved_thread(processor_set_t p, uint64_t now)
{
	sched_clutch_root_t root = &p->pset_clutch_root;

	for (int b = TH_BUCKET_SHARE_DF; b < TH_BUCKET_SCHED_MAX; b++) {
		if (!bitmap_test(root->scr_unbound_runnable_bitmap, b)) {
			continue;
		}
		thread_t th = sched_clutch_thread_unbound_lookup(root, &root->scr_unbound_buckets[b]);
		if (th != THREAD_NULL && th->map != kernel_map && !SCHED_CLUTCH_THREAD_CLUSTER_BOUND(th) &&
		    th->last_made_runnable_time < now && now - th->last_made_runnable_time >= lv_starve_abs &&
		    pmap_shadow_thread_auto(th)) {
			return th;
		}
	}
	return THREAD_NULL;
}

/* a P CPU is about to pick its next thread (its pset locked): wake one idle 4 KiB CPU for a starved thread */
static void
lv_mix_starve_check(processor_set_t pset)
{
	if (__improbable(lv_starve_init == 0)) {
		uint32_t ms = 4;
		(void)PE_parse_boot_argn("lv_mix_starve", &ms, sizeof(ms));
		nanoseconds_to_absolutetime((uint64_t)ms * NSEC_PER_MSEC, &lv_starve_abs);
		lv_starve_init = 1;
	}
	if (lv_starve_abs == 0 || lv_mix_e_cluster < 0 || lv_mix_pset_4k(pset) || lv_mix_starving != 0 ||
	    sched_clutch_root_count(&pset->pset_clutch_root) == 0) {
		return;
	}
	uint64_t now = mach_absolute_time();
	if (now - lv_starve_last < lv_starve_abs / 4) {
		return;
	}
	lv_starve_last = now;
	processor_set_t e = pset_array[lv_mix_e_cluster];
	if (e == PROCESSOR_SET_NULL) {
		return;
	}
	uint64_t idle = e->cpu_state_map[PROCESSOR_IDLE] & e->recommended_bitmask;
	if (idle == 0 || lv_mix_starved_thread(pset, now) == THREAD_NULL) {
		return;
	}
	lv_mix_starving = 1;
	lv_mix_starve_sig++;
	machine_signal_idle(processor_array[lsb_first(idle)]);
}

/* an idle 4 KiB CPU (its pset unlocked) takes the starved thread */
static thread_t
lv_mix_starve_steal(uint64_t now)
{
	processor_set_t from = pset_array[lv_mix_e_cluster == 0 ? 1 : 0];       /* two clusters: the other one is P */
	thread_t thread = THREAD_NULL;

	if (lv_starve_abs == 0 || lv_mix_e_cluster < 0 || from == PROCESSOR_SET_NULL) {
		return THREAD_NULL;
	}
	pset_lock(from);
	lv_mix_starving = 0;
	if (sched_clutch_root_count(&from->pset_clutch_root) != 0) {
		thread = lv_mix_starved_thread(from, now);
	}
	if (thread != THREAD_NULL) {
		sched_clutch_thread_remove(&from->pset_clutch_root, thread, now, SCHED_CLUTCH_BUCKET_OPTIONS_SAMEPRI_RR);
		sched_update_pset_load_average(from, now);
		thread->lv_on_e = 1;
		lv_mix_starve_n++;
	}
	pset_unlock(from);
	return thread;
}
#endif /* TOPAZ_MIXED */

static thread_t
sched_edge_choose_thread(
	processor_t      processor,
	int              priority,
	__unused ast_t            reason)
{
#if defined(TOPAZ_MIXED)
	lv_mix_starve_check(processor->processor_set);  /* lavender (mk_mixstarve.py) */
#endif
''')
patch(C, '''sched_edge_processor_queue_empty(processor_t processor)
{
	return (sched_clutch_root_count(sched_clutch_processor_root_clutch(processor)) == 0) &&
''', '''sched_edge_processor_queue_empty(processor_t processor)
{
#if defined(TOPAZ_MIXED)
	if (lv_mix_starving != 0 && lv_mix_pset_4k(processor->processor_set)) {
		return false;           /* lavender (mk_mixstarve.py): leave idle, go and take the starved thread */
	}
#endif
	return (sched_clutch_root_count(sched_clutch_processor_root_clutch(processor)) == 0) &&
''')
patch(C, '''	bit_clear(pset->pending_spill_cpu_mask, processor->cpu_id);

	/* Each of the operations acquire the lock for the pset they target */
	pset_unlock(pset);

''', '''	bit_clear(pset->pending_spill_cpu_mask, processor->cpu_id);

	/* Each of the operations acquire the lock for the pset they target */
	pset_unlock(pset);

#if defined(TOPAZ_MIXED)
	if (lv_mix_pset_4k(pset)) {
		thread = lv_mix_starve_steal(ctime);    /* lavender (mk_mixstarve.py) */
		if (thread != THREAD_NULL) {
			return thread;
		}
	}
#endif
''')
patch(C, '''	/* Bound threads don't call this function */
	assert(thread->bound_processor == PROCESSOR_NULL);
	processor_t chosen_processor = PROCESSOR_NULL;
''', '''	/* Bound threads don't call this function */
	assert(thread->bound_processor == PROCESSOR_NULL);
	processor_t chosen_processor = PROCESSOR_NULL;
#if defined(TOPAZ_MIXED)
	thread->lv_on_e = 0;            /* lavender (mk_mixstarve.py): made runnable again: it queues for P */
#endif
''')
print('ok')
