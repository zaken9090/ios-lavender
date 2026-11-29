"""lavender: interactive work stays on the Gold (P) cores on the AMP kernel (patch 1205, PLAN S2; lv_amp_uip).

Series abA / abB (3 boots each, 2026-11-29): 4 KiB kernel on eight cores against the 16 KiB one on four Gold
cores - late frames 1.05 % vs 1.95 %, frames started late 4.0 vs 13.6 per 1000, but home 22.3 vs 25.3 and
Settings 51.7 vs 58.0 fps. The 4 KiB granule alone costs only 2-4 % (t4k vs t16, same four cores). The rest
comes with the Silver cores: the Edge scheduler's default P->E edge allows migration and stealing, so an
idle Silver core takes the highest queued thread off the Gold cluster - often an interactive one - and runs
it at a fraction of the speed. On Apple's chips CLPC keeps such threads on P.

Now threads in the FIXPRI, FG and IN buckets (fixed priority, user-interactive, user-initiated) are never
migrated to, chosen for, or stolen by an E cluster; DF, UT and BG still are (UT/BG prefer E: 1203).
lv_amp_uip=0: the base behaviour; lv_amp_uip=2: default-QoS (DF) work stays on P too.

usage: python mk_ampuip.py XNU_TREE   (after mk_ampute.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


sc = f'{tree}/osfmk/kern/sched_clutch.c'
patch(sc, '''static thread_t
sched_edge_steal_thread(processor_set_t pset, uint64_t candidate_pset_bitmap)
{''', '''#if __AMP__
/*
 * lavender (mk_ampuip.py): fixed-priority, user-interactive and user-initiated work is not moved to an E
 * cluster (CLPC's job on Apple's chips). boot-arg lv_amp_uip, default 1.
 */
static bool
lv_uip_bucket_blocked(sched_bucket_t bucket, processor_set_t dst)
{
	static int on = -1;
	if (on < 0) {
		uint32_t v = 1;
		(void)PE_parse_boot_argn("lv_amp_uip", &v, sizeof(v));
		on = (int)v;            /* 1: FIXPRI FG IN; 2: and DF */
	}
	return on && dst != NULL && dst->pset_type == CLUSTER_TYPE_E &&
	       (bucket == TH_BUCKET_FIXPRI || bucket == TH_BUCKET_SHARE_FG || bucket == TH_BUCKET_SHARE_IN ||
	       (on >= 2 && bucket == TH_BUCKET_SHARE_DF));
}

/* an E core would take the source cluster's highest queued thread: not when it is interactive */
static bool
lv_uip_steal_blocked(processor_set_t thief, processor_set_t from)
{
	if (thief->pset_type != CLUSTER_TYPE_E) {
		return false;
	}
	sched_clutch_root_bucket_t rb = sched_clutch_root_highest_root_bucket(&from->pset_clutch_root, mach_absolute_time(),
	    SCHED_CLUTCH_HIGHEST_ROOT_BUCKET_UNBOUND_ONLY);
	return rb != NULL && lv_uip_bucket_blocked(rb->scrb_bucket, thief);
}
#endif

static thread_t
sched_edge_steal_thread(processor_set_t pset, uint64_t candidate_pset_bitmap)
{''')
patch(sc, '''		pset_lock(steal_from_pset);
		if (sched_edge_steal_possible(pset, steal_from_pset)) {''', '''		pset_lock(steal_from_pset);
		if (sched_edge_steal_possible(pset, steal_from_pset)
#if __AMP__
		    && !lv_uip_steal_blocked(pset, steal_from_pset)        /* lavender (mk_ampuip.py) */
#endif
		    ) {''')
patch(sc, '''	sched_clutch_edge *edge = preferred_pset->sched_edges;
	if (edge[cluster_id].sce_migration_allowed == false) {
		return false;
	}''', '''	sched_clutch_edge *edge = preferred_pset->sched_edges;
	if (edge[cluster_id].sce_migration_allowed == false) {
		return false;
	}
#if __AMP__
	if (lv_uip_bucket_blocked(thread->th_sched_bucket, dst_pset)) {     /* lavender (mk_ampuip.py) */
		return false;
	}
#endif''')
patch(sc, '''	uint32_t preferred_cluster_id = sched_edge_thread_preferred_cluster(thread);
	if (preferred_cluster_id == pset->pset_cluster_id) {
		return true;
	} else {''', '''	uint32_t preferred_cluster_id = sched_edge_thread_preferred_cluster(thread);
	if (preferred_cluster_id == pset->pset_cluster_id) {
		return true;
	}
#if __AMP__
	else if (lv_uip_bucket_blocked(thread->th_sched_bucket, pset)) {    /* lavender (mk_ampuip.py) */
		return false;
	}
#endif
	else {''')
print('ok')
