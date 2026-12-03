"""lavender mixed granule: the load-average overflow is the default; the "starved thread" path is removed (patch 1251).

Series ka-kg (2026-12-04, 80 s after boot, three boots each; processes killed for "extension check-in timeout"):
no overflow 3 / 2 / 5; starved threads only (1249, lv_mix_starve 4 or 2 ms, with or without the UI processes)
0-1 a boot (LockScreenPeople); load-average overflow at 256 with backboardd / SpringBoard kept out (1248 + 1250)
0 / 0 / 0, and 0 / 0 / 0 with the foreground application kept on Gold too. With the overflow on, the starved path
took 4-5 thousand threads against 400 thousand placements and changed nothing: it goes (thread->lv_on_e, the idle
E CPU's wake and take, lv_mix_starve). lv_mix_load defaults to 256 again.

usage: python mk_mixclean.py XNU_TREE   (after mk_mixui.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


def cut(path, start, end):
    """remove from `start` up to (not including) `end`"""
    s = open(path, newline='').read()
    assert s.count(start) == 1, (path, start[:80], s.count(start))
    a = s.index(start)
    b = s.index(end, a)
    s = s[:a] + s[b:]
    open(path, 'w', newline='\n').write(s)


T = f'{tree}/osfmk/kern/thread.h'
patch(T, '''#if defined(TOPAZ_MIXED)
	uint8_t                 lv_on_e;                /* lavender (mk_mixstarve.py): taken by a 4 KiB CPU after waiting for P */
#endif
''', '')

S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(S, '''uint32_t lv_mix_load = 0;               /* lv_mix_load: P load average (24.8) from which its threads may use E; 0 never (mk_mixstarve.py) */
uint64_t lv_mix_starve_n, lv_mix_starve_sig;    /* (mk_mixstarve.py) threads taken by E after waiting, signals to idle E CPUs */
''', '''uint32_t lv_mix_load = 256;             /* lv_mix_load: P load average (24.8) from which its threads may use E; 0 never */
''')
patch(S, '''		printf("LVMIX auto: %u auto shadows made, starved threads taken %llu (signals %llu), load overflow allowed %llu, "
		    "refused %llu (lv_mix_load %u)\\n", lvm_auto_n, lv_mix_starve_n, lv_mix_starve_sig, lv_mix_ovf_yes,
		    lv_mix_ovf_no, lv_mix_load);
''', '''		printf("LVMIX auto: %u auto shadows made, onto E allowed %llu, refused %llu (lv_mix_load %u)\\n", lvm_auto_n,
		    lv_mix_ovf_yes, lv_mix_ovf_no, lv_mix_load);
''')

C = f'{tree}/osfmk/kern/sched_clutch.c'
patch(C, '''	       !(thread->lv_on_e != 0 && pmap_shadow_thread_auto(thread)) &&                            /* (mk_mixstarve.py) */
''', '')
patch(C, '''
/* lavender (mk_mixstarve.py) */
extern uint64_t lv_mix_starve_n, lv_mix_starve_sig;
static uint32_t lv_mix_starving;        /* a P run queue holds a thread an idle 4 KiB CPU may take */
static uint64_t lv_starve_abs;          /* lv_mix_starve in absolute time; 0 = off */
static uint64_t lv_starve_last;
static int lv_starve_init;
''', '')
cut(C, '''#if defined(TOPAZ_MIXED)
/*
 * lavender (mk_mixstarve.py): pset (a P cluster) is locked.''', '''static thread_t
sched_edge_choose_thread(
	processor_t      processor,''')
patch(C, '''#if defined(TOPAZ_MIXED)
	lv_mix_starve_check(processor->processor_set);  /* lavender (mk_mixstarve.py) */
#endif
''', '')
patch(C, '''#if defined(TOPAZ_MIXED)
	if (lv_mix_starving != 0 && lv_mix_pset_4k(processor->processor_set)) {
		return false;           /* lavender (mk_mixstarve.py): leave idle, go and take the starved thread */
	}
#endif
''', '')
patch(C, '''#if defined(TOPAZ_MIXED)
	if (lv_mix_pset_4k(pset)) {
		thread = lv_mix_starve_steal(ctime);    /* lavender (mk_mixstarve.py) */
		if (thread != THREAD_NULL) {
			return thread;
		}
	}
#endif
''', '')
patch(C, '''#if defined(TOPAZ_MIXED)
	thread->lv_on_e = 0;            /* lavender (mk_mixstarve.py): made runnable again: it queues for P */
#endif
''', '')
for p in (T, S, C):
    assert 'mk_mixstarve' not in open(p).read().replace('(mk_mixstarve.py)\n', ''), p
print('ok')
