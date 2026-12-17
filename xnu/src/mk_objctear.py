"""lavender: a method cache entry read half written (patch 1483).

libobjc keeps a method cache entry {imp, sel} in 16 bytes, writes it with one stp and reads it with one ldp, with no
barrier: Apple's cores make an aligned 16-byte pair one access (what ARMv8.4 calls LSE2). Cortex-A73 and A53 promise that
for each half only. Another CPU can see the new sel beside the old imp, which is 0: objc_msgSend takes the hit, and as the
imp is kept xored with the class it jumps to the class itself. Seen as SIGBUS/SIGSEGV with pc = x16 = x17 in 71 logs of
33 processes (SpringBoard, geod, lsd, donotdisturbd, mediaserverd, ...), about one boot in 25.

The fault is where it can be put right at no cost to anything else: a user instruction abort that is about to become a
signal, pc = x16 (the class) = x17 (the imp), x13 + 16 = the entry
(ldp x17, x9, [x13], #-16). Its sel must be x1 and x9. The whole entry is read by now:
the imp goes to x17 and pc, all argument registers are still the caller's. Boot-arg lv_objctear=0: off.

usage: python mk_objctear.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/osfmk/arm64/sleh.c'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''static void
handle_user_abort(arm_saved_state_t *state, uint32_t esr, vm_offset_t fault_addr,
    fault_status_t fault_code, vm_prot_t fault_type, expected_fault_handler_t expected_fault_handler)
{
''', '''/* lavender (mk_objctear.py): objc_msgSend jumped to the class: its cache entry was read half written. True: go on */
static TUNABLE(bool, lv_objctear, "lv_objctear", true);
static _Atomic uint32_t lv_objctear_n;

static bool
lv_objc_torn_entry(arm_saved_state_t *state, vm_offset_t fault_addr, vm_prot_t fault_type)
{
	if (!lv_objctear || !(fault_type & VM_PROT_EXECUTE) || !is_saved_state64(state)) {
		return false;
	}
	uint64_t cls = get_saved_state_pc(state);
	uint64_t at = get_saved_state_reg(state, 13) + 16;    /* ldp x17, x9, [x13], #-16 */
	uint64_t sel = get_saved_state_reg(state, 1);
	if (cls == 0 || cls != fault_addr || cls != get_saved_state_reg(state, 16) ||
	    cls != get_saved_state_reg(state, 17) || sel == 0 || sel != get_saved_state_reg(state, 9) ||
	    (at & 15) != 0) {
		return false;
	}
	for (unsigned i = 0; i < 100; i++) {
		uint64_t entry[2] = { 0, 0 };    /* imp ^ class, sel */
		if (copyin((user_addr_t)at, (char *)entry, sizeof(entry)) != 0 || entry[1] != sel) {
			return false;
		}
		if (entry[0] != 0) {
			uint64_t imp = entry[0] ^ cls;
			uint32_t n = os_atomic_inc(&lv_objctear_n, relaxed);
			if (n <= 50) {
				printf("LV OBJC: pid %d: method cache entry 0x%llx was read half written, imp 0x%llx, going on (%u)\\n",
				    proc_selfpid(), at, imp, n);
			}
			set_saved_state_reg(state, 17, imp);
			set_saved_state_pc(state, imp);
			return true;
		}
		delay(1);
	}
	return false;
}

static void
handle_user_abort(arm_saved_state_t *state, uint32_t esr, vm_offset_t fault_addr,
    fault_status_t fault_code, vm_prot_t fault_type, expected_fault_handler_t expected_fault_handler)
{
''')
sub('''			panic("vm_fault() KERN_FAILURE from user fault on thread %p", thread);
		}
''', '''			panic("vm_fault() KERN_FAILURE from user fault on thread %p", thread);
		}

		if (lv_objc_torn_entry(state, fault_addr, fault_type)) {
			return;
		}
''')
i = s.index('static TUNABLE(bool, lv_objctear')
if 'proc_selfpid(void)' not in s:
    j = s.rfind('/* lavender (mk_objctear.py)', 0, i)
    s = s[:j] + 'extern int proc_selfpid(void);\n' + s[j:]
open(p, 'w', newline='').write(s)
