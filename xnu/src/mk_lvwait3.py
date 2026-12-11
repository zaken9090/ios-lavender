"""lavender: lv:wait names the receiver of the port at the end of a sync-IPC chain (patch 1381, on top of 1378).

A waiter whose turnstile ends at a thread (the "owner") could be blocked on a port that is still in launchd's
space (a service the daemon never checked in: launchd's watchport boost points at the daemon's main thread) or
on one the daemon holds but does not service. The thread line now ends with "| port rcv NAME pid P wp W":
the task whose space holds the port's receive right and whether the port is a task watchport.

usage: python mk_lvwait3.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


K = f'{tree}/osfmk/kern/kern_stackshot.c'
patch(K, '''			if (opid < 0 && last != NULL && ttype == TURNSTILE_SYNC_IPC && last->ts_proprietor != 0) {''',
      '''			if (last != NULL && ttype == TURNSTILE_SYNC_IPC && last->ts_proprietor != 0) {
				ipc_port_t rport = (ipc_port_t)last->ts_proprietor;
				ipc_space_t rsp = ip_in_a_space(rport) ? rport->ip_receiver : NULL;
				if (rsp != NULL && rsp->is_task != NULL) {
					rpid = task_pid(rsp->is_task);
					proc_name(rpid, rname, sizeof(rname));
				}
				rwp = rport->ip_has_watchport;
			}
			if (opid < 0 && last != NULL && ttype == TURNSTILE_SYNC_IPC && last->ts_proprietor != 0) {''')
patch(K, '''		unsigned nb = 0, hops = 0, oflags = 0, ttype = 0;
		int opid = -1;
		char oname[MAXCOMLEN + 1] = "-";
''', '''		unsigned nb = 0, hops = 0, oflags = 0, ttype = 0, rwp = 0;
		int opid = -1, rpid = -1;
		char oname[MAXCOMLEN + 1] = "-", rname[MAXCOMLEN + 1] = "-";
''')
patch(K, '''		    "pc %#llx lr %#llx\\n",
		    thread_tid(th), th->state, th->block_hint, (uint64_t)th->wait_event, oname, opid, otid, ttype, oflags, hops,
		    pc & 0x0000007fffffffffULL, lr & 0x0000007fffffffffULL);''', '''		    "pc %#llx lr %#llx | port rcv %s pid %d wp %u\\n",
		    thread_tid(th), th->state, th->block_hint, (uint64_t)th->wait_event, oname, opid, otid, ttype, oflags, hops,
		    pc & 0x0000007fffffffffULL, lr & 0x0000007fffffffffULL, rname, rpid, rwp);''')
print('mk_lvwait3: ok')
