"""lavender: utility / background work prefers the Silver (E) cluster on the AMP kernel (patch 1203, PLAN S2).

On Apple's chips CLPC tells the Edge scheduler, per thread group and QoS bucket, which cluster to prefer
(sched_edge_tg_preferred_cluster_change); utility and background QoS go to the E cores. Without CLPC every
bucket of every thread group prefers pset0 (Gold, P) and threads reach the Silver cores only when the Gold
ones are busy - whichever thread that is, backboardd's render thread included (run k8c: render avg 4.0 ms
vs 3.4 ms on four Gold cores alone).

Now a new thread group's UT and BG buckets prefer the E cluster; FIXPRI, FG, IN, DF stay on P (and the Edge
scheduler still spills either way when a cluster is busy). boot-arg lv_amp_ute=0: everything on P as before.
With Silver at 1382 MHz (run k8d) it cost Settings fps; with 1747 MHz (1202, runs k8e / k8f) it cut late
frames from 1.5 % to 0.9-1.2 % and frames started late from 90 to 25 at the same Settings fps: default 1. Thread groups made before the E cluster exists keep P.

usage: python mk_ampute.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


sc = f'{tree}/osfmk/kern/sched_clutch.c'
patch(sc, '''#include <sys/kdebug.h>
''', '''#include <sys/kdebug.h>
#include <pexpert/pexpert.h>        /* lavender (mk_ampute.py) */
''')
patch(sc, '''	os_atomic_store(&clutch_bucket_group->scbg_preferred_cluster, pset0.pset_cluster_id, relaxed);
	/*
	 * All thread groups should be initialized to be interactive;''', '''	uint32_t preferred = pset0.pset_cluster_id;
#if __AMP__
	/* lavender (mk_ampute.py): utility / background prefer the E cluster, as CLPC recommends on Apple's chips */
	static int lv_ute = -1;
	if (lv_ute < 0) {
		uint32_t v = 1;         /* runs k8e / k8f (Silver 1747 MHz): late frames 1.5 % -> 0.9-1.2 %, frames started late 90 -> 25 */
		(void)PE_parse_boot_argn("lv_amp_ute", &v, sizeof(v));
		lv_ute = v != 0;
	}
	if (lv_ute && (bucket == TH_BUCKET_SHARE_UT || bucket == TH_BUCKET_SHARE_BG)) {
		for (int i = 0; i < max_clusters; i++) {
			processor_set_t p = pset_array[i];
			if (p != NULL && p->pset_cluster_type == PSET_AMP_E) {
				preferred = p->pset_cluster_id;
				break;
			}
		}
	}
#endif
	os_atomic_store(&clutch_bucket_group->scbg_preferred_cluster, preferred, relaxed);
	/*
	 * All thread groups should be initialized to be interactive;''')
print('ok')
