"""lavender: sweetprof also names who runs the kernel samples - "SPF NAME k lr" and "k lr2" (patch 1216).

Profile pg1 (2026-11-30, backboardd, home screen): 1247 of 3627 kernel samples (7.6 % of all) sit at
ml_set_interrupts_enabled_with_debug+0x114: the sampling IPI waits until interrupts are on again, so that pc
stands for every stretch with interrupts off, whoever ran it. Each kernel sample now also keeps lr and the
return address one frame up (x29 -> [fp + 8], read only when fp lies on the thread's kernel stack), and the
report lists the 30 most common of each for kernel samples (tools/ksym.py names them).

usage: python mk_profkcaller.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


E = f'{tree}/osfmk/kern/exception.c'
patch(E, '''static uint64_t lvp_pc[LVP_N], lvp_lr[LVP_N];
''', '''static uint64_t lvp_pc[LVP_N], lvp_lr[LVP_N];
static uint64_t lvp_lr2[LVP_N];                 /* lavender (mk_profkcaller.py): kernel samples, one frame up */
''')
patch(E, '''	lvp_lr[i] = get_saved_state_lr(is);
	lvp_tid[i] = thread_tid(th);''', '''	lvp_lr[i] = get_saved_state_lr(is);
	lvp_tid[i] = thread_tid(th);
	lvp_lr2[i] = 0;
	if (!lvp_user[i]) {
		uint64_t fp = get_saved_state_fp(is), lo = th->kernel_stack, hi = lo + kernel_stack_size;
		if (fp >= lo && fp + 16 <= hi && (fp & 7) == 0) {
			lvp_lr2[i] = ((const uint64_t *)fp)[1];
		}
	}''')
patch(E, r'''	lvp_top(name, "u lr", ubuf, nu, 40, map);
	printf("SPF %s: done\n", name);''', r'''	lvp_top(name, "u lr", ubuf, nu, 40, map);
	nk = 0;
	for (uint32_t i = 0; i < n; i++) {
		if (!lvp_user[i]) {
			kbuf[nk++] = lvp_lr[i];
		}
	}
	lvp_top(name, "k lr", kbuf, nk, 30, NULL);     /* lavender (mk_profkcaller.py) */
	nk = 0;
	for (uint32_t i = 0; i < n; i++) {
		if (!lvp_user[i] && lvp_lr2[i] != 0) {
			kbuf[nk++] = lvp_lr2[i];
		}
	}
	lvp_top(name, "k lr2", kbuf, nk, 30, NULL);
	printf("SPF %s: done\n", name);''')
print('ok')
