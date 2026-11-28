"""lavender: the LVG line's GPU counters as a switch, to test them against TP clock gating (patch 1180).

Gating TP together with SP and UCHE froze the whole phone (cl1, ch1; ck1 hung the GPU), while every group
alone ran clean. SP, TP and UCHE are three of the four blocks whose performance counters we select in
a5_hw_init and read every second for the LVG line (mk_gpucounters.py, 1164; RB is the fourth and gates
fine). Qualcomm's KGSL and Linux's msm driver turn clock gating off before reading certain GPU registers
(register dumps), since reading a gated block can hang the bus - which would freeze the CPU, not only the
GPU. lv_gpu_ctr=0 leaves those counters unselected and unread (no LVG line); default 1 = as before. The
busy counter (RBBM 0) and the CP and SP 0 selects stay (LVM's gpu %).

usage: python mk_gpuctroff.py XNU_TREE   (after mk_gpu647.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rpm = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(rpm, '''	/* lavender: counters of the LVG line (xnu/src/mk_gpucounters.py): UCHE, TP, SP, RB select registers */
	g_w(0x0ea0, 4);''', '''	/* lavender: counters of the LVG line (xnu/src/mk_gpucounters.py): UCHE, TP, SP, RB select registers */
	uint32_t lvg_ctr = 1;                           /* lv_gpu_ctr=0: none of them (mk_gpuctroff.py) */
	PE_parse_boot_argn("lv_gpu_ctr", &lvg_ctr, sizeof(lvg_ctr));
	if (lvg_ctr != 0) {
	g_w(0x0ea0, 4);''')
patch(rpm, '''	g_w(0x0cd3, 3);                                 /* RB 3: stall cycles, FIFO 0 full */
''', '''	g_w(0x0cd3, 3);                                 /* RB 3: stall cycles, FIFO 0 full */
	}
''')
adr = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
patch(adr, '''	static const uint16_t reg[14] = { 0x408, 0x40a, 0x40c, 0x40e, 0x418, 0x41a, 0x41c, 0x428, 0x42a, 0x42c, 0x440, 0x442, 0x444, 0x446 };

	if (!ready) {
		return false;
	}''', '''	static const uint16_t reg[14] = { 0x408, 0x40a, 0x40c, 0x40e, 0x418, 0x41a, 0x41c, 0x428, 0x42a, 0x42c, 0x440, 0x442, 0x444, 0x446 };
	static int on = -1;                     /* lv_gpu_ctr=0: not read (mk_gpuctroff.py) */

	if (on < 0) {
		uint32_t v = 1;
		PE_parse_boot_argn("lv_gpu_ctr", &v, sizeof(v));
		on = v != 0;
	}
	if (!ready || !on) {
		return false;
	}''')
print('ok')
