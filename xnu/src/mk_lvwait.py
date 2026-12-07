"""lavender: lv:wait NAME over USB (patch 1296, diagnostics).

A hung app shows no CPU and no log (Settings' Privacy & Security page, 2026-12-07): "lv:wait NAME" prints for
every thread of every process named NAME (p_comm) what it waits on, with stackshot's own helpers (the switch of
stackshot_thread_wait_owner_info, without the port-label lookup that needs a stackshot buffer, plus the waiting
turnstile's inheritor), the user PC/LR and a frame-pointer backtrace (up to 12 frames, read with
vm_map_read_user), and the dyld shared cache slide of the task, for symbolication on the host:

  LV WAIT NAME pid P: N threads, shared cache slide 0x...
  LV WAIT tid T state S hint H event E | owner O ctx C | ts flags F ctx X hops K | pc 0x.. lr 0x.. | bt 0x.. 0x..

hint = block_hint (kThreadWait*: 1 port receive, 2 port send, 9 user lock, 10 pthread mutex, 13 workloop sync
wait, ...). The helpers read without locks (made for the debugger), so a value may be stale; diagnostics only.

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
		thread_waitinfo_v2_t wi = {};
		thread_waitinfo_t *w1 = (thread_waitinfo_t *)&wi;
		thread_turnstileinfo_v2_t tsi = {};
		struct ipc_service_port_label *ispl = NULL;
		uint64_t pc = 0, lr = 0, fp = 0, bt[12] = {};
		unsigned nb = 0;

		th = list[i];
		wi.waiter = thread_tid(th);
		wi.wait_type = th->block_hint;
		if (th->state & TH_WAIT) {
			switch (wi.wait_type) {
			case kThreadWaitKernelMutex:
				kdp_lck_mtx_find_owner(th->waitq.wq_q, th->wait_event, w1);
				break;
			case kThreadWaitPortReceive:
				kdp_mqueue_recv_find_owner(th->waitq.wq_q, th->wait_event, &wi, &ispl);
				break;
			case kThreadWaitPortSend:
				kdp_mqueue_send_find_owner(th->waitq.wq_q, th->wait_event, &wi, &ispl);
				break;
			case kThreadWaitSemaphore:
				kdp_sema_find_owner(th->waitq.wq_q, th->wait_event, w1);
				break;
			case kThreadWaitUserLock:
				kdp_ulock_find_owner(th->waitq.wq_q, th->wait_event, w1);
				break;
			case kThreadWaitPThreadMutex:
			case kThreadWaitPThreadRWLockRead:
			case kThreadWaitPThreadRWLockWrite:
			case kThreadWaitPThreadCondVar:
				kdp_pthread_find_owner(th, w1);
				break;
			case kThreadWaitWorkloopSyncWait:
				kdp_workloop_sync_wait_find_owner(th, th->wait_event, w1);
				break;
			default:
				break;
			}
			struct turnstile *ts = thread_get_waiting_turnstile(th);
			if (ts != NULL) {
				kdp_turnstile_fill_tsinfo(ts, &tsi, &ispl);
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
		printf("LV WAIT tid %llu state %#x hint %d event %#llx | owner %#llx ctx %#llx | ts flags %#llx ctx %#llx hops %u | "
		    "pc %#llx lr %#llx | bt %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx\\n",
		    wi.waiter, th->state, wi.wait_type, (uint64_t)th->wait_event, wi.owner, wi.context, tsi.turnstile_flags,
		    tsi.turnstile_context, tsi.number_of_hops, pc & 0x0000007fffffffffULL, lr & 0x0000007fffffffffULL,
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
