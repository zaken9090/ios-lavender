"""lavender: lv:wait NAME over USB (patch 1296, diagnostics).

A hung app shows no CPU and no log (Settings' Privacy & Security page, 2026-12-07): "lv:wait NAME" prints for
every thread of every process named NAME (p_comm) what it waits on, with the waiting turnstile's inheritor chain (a
thread = the owner; at the end of the chain the sync-IPC port's receiver task; stackshot's kdp_ helpers panic
outside the debugger), the user PC/LR and a frame-pointer backtrace (up to 12 frames, read with
vm_map_read_user), and the dyld shared cache slide of the task, for symbolication on the host:

  LV WAIT NAME pid P: N threads, shared cache slide 0x...
  LV WAIT tid T state S hint H event E | owner NAME pid P tid T (ts type Y flags F hops K) | pc .. lr .. | bt ..

hint = block_hint (kThreadWait*: 1 port receive, 2 port send, 9 user lock, 10 pthread mutex, 13 workloop sync
wait, ...). Read without locks, so a value may be stale; diagnostics only.

usage: python mk_lvwait.py XNU_TREE   (after mk_lvkill.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


K = f'{tree}/osfmk/kern/kern_stackshot.c'
s = open(K, newline='').read()
s += '''
/* lavender (mk_lvwait.py): lv:wait NAME - what every thread of a process waits on (diagnostics) */
#include <ipc/ipc_port.h>
#include <ipc/ipc_space.h>
#include <kern/turnstile.h>
extern void proc_name(int pid, char *buf, int size);
void lv_wait_dump(task_t task, int pid, const char *name);

void
lv_wait_dump(task_t task, int pid, const char *name)
{
	thread_t th, list[64];
	unsigned n = 0, total = 0;
	uint32_t slide = 0;
	vm_shared_region_t sr = vm_shared_region_get(task);

	if (sr != NULL) {
		slide = sr->sr_slide;
		vm_shared_region_deallocate(sr);
	}
	task_lock(task);
	queue_iterate(&task->threads, th, thread_t, task_threads) {
		total++;
		if (n < 64) {
			thread_reference(th);
			list[n++] = th;
		}
	}
	task_unlock(task);
	printf("LV WAIT %s pid %d: %u threads, shared cache slide %#x\\n", name, pid, total, slide);
	for (unsigned i = 0; i < n; i++) {
		uint64_t pc = 0, lr = 0, fp = 0, bt[12] = {}, otid = 0;
		unsigned nb = 0, hops = 0, oflags = 0, ttype = 0;
		int opid = -1;
		char oname[MAXCOMLEN + 1] = "-";

		th = list[i];
		if (th->state & TH_WAIT) {
			/* the waiting turnstile's inheritor chain: a thread (the owner), or the port's receiver at its end */
			struct turnstile *ts = thread_get_waiting_turnstile(th), *last = ts;
			while (ts != NULL && hops < 8) {
				void *inh = (void *)ts->ts_inheritor;
				oflags = ts->ts_inheritor_flags;
				last = ts;
				if ((oflags & TURNSTILE_INHERITOR_THREAD) && inh != NULL) {
					thread_t ot = (thread_t)inh;
					otid = thread_tid(ot);
					opid = task_pid(get_threadtask(ot));
					break;
				}
				if ((oflags & TURNSTILE_INHERITOR_TURNSTILE) && inh != NULL) {
					ts = (struct turnstile *)inh;
					hops++;
					continue;
				}
				break;
			}
			if (last != NULL) {
				ttype = atomic_load_explicit(&last->ts_type_gencount, memory_order_relaxed) & 0xff;
			}
			if (opid < 0 && last != NULL && ttype == TURNSTILE_SYNC_IPC && last->ts_proprietor != 0) {
				ipc_port_t port = (ipc_port_t)last->ts_proprietor;
				ipc_space_t sp = ip_in_a_space(port) ? port->ip_receiver : NULL;   /* no lock: ip_get_receiver asserts it */
				if (sp != NULL && sp->is_task != NULL) {
					opid = task_pid(sp->is_task);
				}
			}
			if (opid >= 0) {
				proc_name(opid, oname, sizeof(oname));
			}
		}
		if (th->machine.upcb != NULL) {
			pc = get_saved_state_pc(th->machine.upcb);
			lr = get_saved_state_lr(th->machine.upcb);
			fp = get_saved_state_fp(th->machine.upcb);
		}
		while (nb < 12 && fp != 0 && (fp & 7) == 0) {
			uint64_t fr[2];
			if (vm_map_read_user(task->map, fp, fr, sizeof(fr)) != KERN_SUCCESS) {
				break;
			}
			bt[nb++] = fr[1] & 0x0000007fffffffffULL;    /* strip PAC bits */
			if (fr[0] <= fp) {
				break;
			}
			fp = fr[0];
		}
		printf("LV WAIT tid %llu state %#x hint %d event %#llx | owner %s pid %d tid %llu (ts type %u flags %#x hops %u) | "
		    "pc %#llx lr %#llx | bt %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx\\n",
		    thread_tid(th), th->state, th->block_hint, (uint64_t)th->wait_event, oname, opid, otid, ttype, oflags, hops,
		    pc & 0x0000007fffffffffULL, lr & 0x0000007fffffffffULL,
		    bt[0], bt[1], bt[2], bt[3], bt[4], bt[5], bt[6], bt[7], bt[8], bt[9], bt[10], bt[11]);
		thread_deallocate(th);
	}
}
'''
open(K, 'w', newline='\n').write(s)

U = f'{tree}/bsd/dev/sweet_usb.c'
patch(U, '''/* lavender (mk_lvkill.py): lv:kill NAME - SIGKILL to every process of that name (diagnostics) */''',
      '''/* lavender (mk_lvwait.py): lv:wait NAME - what the threads of that process wait on (diagnostics) */
extern void lv_wait_dump(task_t task, int pid, const char *name);

static int
lv_wait_one(proc_t p, void *arg)
{
	const char *name = arg;
	char comm[MAXCOMLEN + 1];

	proc_name(proc_pid(p), comm, sizeof(comm));
	if (proc_pid(p) > 0 && strncmp(comm, name, MAXCOMLEN) == 0 && proc_task(p) != NULL) {
		lv_wait_dump(proc_task(p), proc_pid(p), name);
	}
	return PROC_RETURNED;
}

/* lavender (mk_lvkill.py): lv:kill NAME - SIGKILL to every process of that name (diagnostics) */''')
patch(U, '''	} else if (strncmp(cmd, "lv:kill ", 8) == 0 && cmd[8] != 0) {''', '''	} else if (strncmp(cmd, "lv:wait ", 8) == 0 && cmd[8] != 0) {
		char name[MAXCOMLEN + 1];
		strlcpy(name, cmd + 8, sizeof(name));
		proc_iterate(PROC_ALLPROCLIST, lv_wait_one, name, NULL, NULL);     /* (mk_lvwait.py) */
	} else if (strncmp(cmd, "lv:kill ", 8) == 0 && cmd[8] != 0) {''')
print('ok')
