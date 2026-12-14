r"""lavender DIAG: lv:wait also prints the user registers of running threads and the memory they point at (patch 1432).

A thread spinning in user code (Camera recording: mediaserverd's audio source node bzero-ing ever larger silence
buffers) shows only its pc and backtrace; the values that drive it sit in its callee-saved registers. For a thread
that is not waiting, lv:wait now adds

  LV WAIT regs TID: x19..x28 sp
  LV WAIT mem TID xN ADDR: 12 words at x19, x20, x21 + lv_wait_off, x22 + lv_wait_off (if readable)

The registers are the thread's user state saved at its last entry to the kernel (a page fault, an interrupt).

usage: python mk_lvwaitregs.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/osfmk/kern/kern_stackshot.c'
s = open(path, newline='').read()
old = '''		for (unsigned b = 0; b < nb; b += 12) {
			printf("LV WAIT bt %llu: %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx %#llx\\n",
			    thread_tid(th), bt[b], bt[b + 1], bt[b + 2], bt[b + 3], bt[b + 4], bt[b + 5], bt[b + 6], bt[b + 7],
			    bt[b + 8], bt[b + 9], bt[b + 10], bt[b + 11]);
		}'''
new = old + '''
		/* lavender DIAG (mk_lvwaitregs.py): a running thread's callee-saved registers and what x19/x20 point at */
		if (!(th->state & TH_WAIT) && th->machine.upcb != NULL) {
			uint64_t x[10];
			for (int r = 0; r < 10; r++) {
				x[r] = get_saved_state_reg(th->machine.upcb, 19 + r);
			}
			printf("LV WAIT regs %llu: x19 %#llx x20 %#llx x21 %#llx x22 %#llx x23 %#llx x24 %#llx x25 %#llx x26 %#llx"
			    " x27 %#llx x28 %#llx sp %#llx\\n", thread_tid(th), x[0], x[1], x[2], x[3], x[4], x[5], x[6], x[7], x[8], x[9],
			    get_saved_state_sp(th->machine.upcb));
			static uint32_t woff;           /* lv_wait_off: dump x19..x22 + this (an object's ivars) */
			static bool wread;
			if (!wread) {
				wread = true;
				PE_parse_boot_argn("lv_wait_off", &woff, sizeof(woff));
			}
			for (int r = 0; r < 4; r++) {
				uint64_t m[12];
				uint64_t a = (x[r] & 0x0000007fffffffffULL) + (r >= 2 ? woff : 0);
				if (a < 0x100000000ULL || vm_map_read_user(task->map, a, m, sizeof(m)) != KERN_SUCCESS) {
					continue;
				}
				printf("LV WAIT mem %llu x%d %#llx: %llx %llx %llx %llx %llx %llx %llx %llx %llx %llx %llx %llx\\n",
				    thread_tid(th), 19 + r, a, m[0], m[1], m[2], m[3], m[4], m[5], m[6], m[7], m[8], m[9], m[10], m[11]);
			}
		}'''
assert s.count(old) == 1
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
