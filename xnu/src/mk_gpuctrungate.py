"""lavender: read the LVG counters with TP and UCHE clocked, so all GPU blocks can gate (patch 1181).

Gating TP and UCHE together froze the phone (cl1; full mask: ch1, ck1), any other set ran clean (cm1..cw1),
and the full mask ran clean once the LVG counters were neither selected nor read (lv_gpu_ctr=0, xnu 1180:
cx1, cx2). Reading a gated block's registers can hang the bus - KGSL and Linux turn gating off before
register dumps for that reason. The counters stay (bench.py's Mpx/frame, memory wait and texture misses
come from them): for the read, under the GPU lock, the TP and UCHE clock controls are set to 0 (always on,
as with gating off), read back so the writes have landed, then the counters are read and the controls put
back. lv_gpu_ctr_ungate=0: read as before.

usage: python mk_gpuctrungate.py XNU_TREE   (after mk_gpuctroff.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


adr = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
patch(adr, '''	if (!ready || !on) {
		return false;
	}
	for (uint32_t i = 0; i < count && i < 14; i++) {
		uint32_t lo = gpu_rd(reg[i]);
		out[i] = ((uint64_t)gpu_rd(reg[i] + 1u) << 32) | lo;
	}
	return true;''', '''	if (!ready || !on) {
		return false;
	}
	/* mk_gpuctrungate.py: TP and UCHE clocked while their counters are read */
	static const uint16_t cg[10] = { 0x4a, 0x4b, 0x4e, 0x4f, 0x52, 0x53, 0x5a, 0x5b, 0x5c, 0x5d };
	static int ungate = -1;
	uint32_t was[10];
	if (ungate < 0) {
		uint32_t v = 1;
		PE_parse_boot_argn("lv_gpu_ctr_ungate", &v, sizeof(v));
		ungate = v != 0;
	}
	IOLockLock(hw_lock);
	if (ungate) {
		for (int i = 0; i < 10; i++) {
			was[i] = gpu_rd(cg[i]);
			gpu_wr(cg[i], 0);
		}
		(void)gpu_rd(cg[9]);
		IODelay(1);
	}
	for (uint32_t i = 0; i < count && i < 14; i++) {
		uint32_t lo = gpu_rd(reg[i]);
		out[i] = ((uint64_t)gpu_rd(reg[i] + 1u) << 32) | lo;
	}
	if (ungate) {
		for (int i = 0; i < 10; i++) {
			gpu_wr(cg[i], was[i]);
		}
	}
	IOLockUnlock(hw_lock);
	return true;''')
print('ok')
