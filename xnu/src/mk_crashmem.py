"""lavender: the CRASH lines of a process killed by jetsam also give its memory footprint and its limit.

driverkitd is killed at every boot with reason "ns 1 code 0x7" (jetsam, per-process limit) while reading a dext's
executable; the line did not say how much it held or what the limit was.

usage: python mk_crashmem.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/bsd/kern/kern_exit.c'
s = open(p, newline='').read()
old = '''				    desc != NULL ? desc : "(none)");
			}
'''
assert s.count(old) == 1
s = s.replace(old, '''				    desc != NULL ? desc : "(none)");
				if (p->p_exit_reason->osr_namespace == OS_REASON_JETSAM) {
					/* (mk_crashmem.py) */
					int limit_mb = 0;
					task_get_phys_footprint_limit(proc_task(p), &limit_mb);
					printf("CRASH %s memory: footprint %llu KB, limit %d MB\\n", p->p_comm,
					    get_task_phys_footprint(proc_task(p)) >> 10, limit_mb);
				}
			}
''')
open(p, 'w', newline='\n').write(s)
print('ok')
