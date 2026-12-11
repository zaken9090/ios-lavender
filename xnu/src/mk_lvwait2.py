"""lavender: lv:wait prints 24 return addresses on a second line (patch 1378, on top of mk_lvwait.py).

The USB log cuts lines at about 330 characters, so the 12 frames at the end of the "LV WAIT tid" line were
cut short for deep stacks (SpringBoard waiting in FigXPCRemoteClientCreate: the caller was lost). The thread
line keeps everything up to lr; the frames follow as "LV WAIT bt TID: a b c ..." in two lines of 12.

usage: python mk_lvwait2.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


K = f'{tree}/osfmk/kern/kern_stackshot.c'
patch(K, 'uint64_t pc = 0, lr = 0, fp = 0, bt[12] = {}, otid = 0;',
      'uint64_t pc = 0, lr = 0, fp = 0, bt[24] = {}, otid = 0;')
patch(K, 'while (nb < 12 && fp != 0 && (fp & 7) == 0) {', 'while (nb < 24 && fp != 0 && (fp & 7) == 0) {')
patch(K, '''		    "pc %#llx lr %#llx | bt %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx\\n",
		    thread_tid(th), th->state, th->block_hint, (uint64_t)th->wait_event, oname, opid, otid, ttype, oflags, hops,
		    pc & 0x0000007fffffffffULL, lr & 0x0000007fffffffffULL,
		    bt[0], bt[1], bt[2], bt[3], bt[4], bt[5], bt[6], bt[7], bt[8], bt[9], bt[10], bt[11]);''',
      '''		    "pc %#llx lr %#llx\\n",
		    thread_tid(th), th->state, th->block_hint, (uint64_t)th->wait_event, oname, opid, otid, ttype, oflags, hops,
		    pc & 0x0000007fffffffffULL, lr & 0x0000007fffffffffULL);
		for (unsigned b = 0; b < nb; b += 12) {
			printf("LV WAIT bt %llu: %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx\\n",
			    thread_tid(th), bt[b], bt[b + 1], bt[b + 2], bt[b + 3], bt[b + 4], bt[b + 5], bt[b + 6], bt[b + 7],
			    bt[b + 8], bt[b + 9], bt[b + 10], bt[b + 11]);
		}''')
print('mk_lvwait2: ok')
