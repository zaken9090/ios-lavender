"""lavender DIAG: lv:wait prints each thread's scheduling priority and mode (patch 1462, to be removed).

  LV WAIT tid T pri P base B mode M state ...      (mode: 1 realtime, 2 fixed, 3 timeshare)

usage: python mk_waitpri.py XNU_TREE
"""
import sys
p = f'{sys.argv[1]}/osfmk/kern/kern_stackshot.c'
s = open(p, newline='').read()
o = '''		printf("LV WAIT tid %llu state %#x hint %d event %#llx | owner %s pid %d tid %llu (ts type %u flags %#x hops %u) | "
		    "pc %#llx lr %#llx | port rcv %s pid %d wp %u\\n",
		    thread_tid(th), th->state,'''
assert s.count(o) == 1
s = s.replace(o, '''		printf("LV WAIT tid %llu pri %d base %d mode %d state %#x hint %d event %#llx | owner %s pid %d tid %llu (ts type %u flags %#x hops %u) | "
		    "pc %#llx lr %#llx | port rcv %s pid %d wp %u\\n",
		    thread_tid(th), (int)th->sched_pri, (int)th->base_pri, (int)th->sched_mode, th->state,''')
open(p, 'w', newline='\n').write(s)
print('mk_waitpri: ok')
