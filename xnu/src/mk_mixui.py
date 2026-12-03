"""lavender mixed granule: the UI's own processes never overflow to Silver (patch 1250).

Run ao_g1 (1249, app-open script right after boot): 28175 starved threads taken by Silver, yet the opening animations
still ran at ~30 fps (465 late frames, 375 of them started late, against 140 / 85 without Silver). The threads taken
include default-priority threads of backboardd, SpringBoard and the application being opened: one quantum on an A53
costs them more than the wait for a Gold core.

Now: processes named in lv_mix_noauto (default "backboardd,SpringBoard") get no auto shadow, and a thread of the
foreground application (task role TASK_FOREGROUND_APPLICATION) is not taken (lv_mix_fg=1 takes it).

usage: python mk_mixui.py XNU_TREE   (after mk_mixstarve.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(S, '''static uint32_t lvm_auto_n;
''', '''static uint32_t lvm_auto_n;
static char lvm_noauto[128] = "backboardd,SpringBoard";    /* lv_mix_noauto (mk_mixui.py): never an auto shadow */

static bool
lvm_task_noauto(const char *name, unsigned len)
{
	const char *p = lvm_noauto;

	while (name != NULL && len != 0 && *p != 0) {
		const char *q = p;
		while (*q != 0 && *q != ',') {
			q++;
		}
		if ((size_t)(q - p) == len && strncmp(p, name, len) == 0) {
			return true;
		}
		p = (*q != 0) ? q + 1 : q;
	}
	return false;
}
''')
patch(S, '''	if (!listed && lv_mix_auto == 0) {
		return;
	}
''', '''	if (!listed && (lv_mix_auto == 0 || lvm_task_noauto(name, len))) {
		return;
	}
''')
patch(S, '''		(void)PE_parse_boot_argn("lv_mix_load", &lv_mix_load, sizeof(lv_mix_load));
''', '''		(void)PE_parse_boot_argn("lv_mix_load", &lv_mix_load, sizeof(lv_mix_load));
		(void)PE_parse_boot_arg_str("lv_mix_noauto", lvm_noauto, sizeof(lvm_noauto));  /* (mk_mixui.py) */
''')

C = f'{tree}/osfmk/kern/sched_clutch.c'
patch(C, '''extern uint64_t lv_mix_ovf_yes, lv_mix_ovf_no;
''', '''extern uint64_t lv_mix_ovf_yes, lv_mix_ovf_no;

/* lavender (mk_mixui.py): a thread of the foreground application stays on P (lv_mix_fg=1: may overflow too) */
static int lv_mix_fg = -1;

static inline bool
lv_mix_fg_thread(thread_t thread)
{
	if (__improbable(lv_mix_fg < 0)) {
		uint32_t v = 0;
		(void)PE_parse_boot_argn("lv_mix_fg", &v, sizeof(v));
		lv_mix_fg = (int)v;
	}
	task_t task = get_threadtask(thread);
	return lv_mix_fg == 0 && task != TASK_NULL && task->effective_policy.tep_role == TASK_FOREGROUND_APPLICATION;
}
''')
patch(C, '''	    !pmap_shadow_thread_auto(thread)) {
		return false;
	}
	processor_set_t p = pset_array[lv_mix_e_cluster == 0 ? 1 : 0];  /* two clusters: the other one is P */
''', '''	    !pmap_shadow_thread_auto(thread) || lv_mix_fg_thread(thread)) {
		return false;
	}
	processor_set_t p = pset_array[lv_mix_e_cluster == 0 ? 1 : 0];  /* two clusters: the other one is P */
''')
patch(C, '''		    pmap_shadow_thread_auto(th)) {
			return th;
		}
''', '''		    pmap_shadow_thread_auto(th) && !lv_mix_fg_thread(th)) {
			return th;
		}
''')
print('ok')
