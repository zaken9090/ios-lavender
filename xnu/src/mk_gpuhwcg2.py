"""lavender: GPU clock gating set up the way Xiaomi's KGSL does it for A512 (patch 1178, PLAN S4).

Why: 647 MHz is this chip's stock top clock (bin 0x87), at the same CX voltage and the same single phase we
have (GPU-PLAN 2026-11-29: CX 848 mV ceiling, GFX LDO off, BHS). 620 MHz holds a full bench, 635 MHz stops
the GPU at once (cj1, 55 C). We run with clock gating off (gpu_hwcg=0 since 1140, because gating hung about
once a boot), so every GPU block is clocked all the time - more current and a deeper droop inside the GPU
than stock ever sees. Our gating set-up differed from KGSL's a5xx_regulator_enable() for A512 in one point:
KGSL first halts the SP input clock (RBBM_CLOCK_CNTL = 0x55), writes the gating table, sets the top level
(0xAAA8AA00, ISDB_CNT 0x182) and then turns the SP input clock back on (low byte of RBBM_CLOCK_CNTL to 0).
We wrote the table with the SP clock running. With gating off KGSL writes ISDB_CNT 0x180 (we wrote 0).
The table itself is the same, value for value.
gpu_hwcg=1 (the kernel default) now takes KGSL's sequence; gpu_hwcg=0 is unchanged except ISDB_CNT 0x180.

usage: python mk_gpuhwcg2.py XNU_TREE   (after mk_gpupll.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rpm = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(rpm, '''	if (hwcg != 0) {
		for (unsigned i = 0; i < sizeof(a512_hwcg) / sizeof(a512_hwcg[0]); i++) {
			g_w(a512_hwcg[i][0], a512_hwcg[i][1]);
		}
		g_w(A5_RBBM_CLOCK_CNTL, 0xAAA8AA00);
		g_w(A5_RBBM_ISDB_CNT, 0x182);
	} else {''', '''	if (hwcg != 0) {
		/* lavender (mk_gpuhwcg2.py): KGSL a5xx_regulator_enable() for A512 */
		g_w(A5_RBBM_CLOCK_CNTL, 0x00000055);    /* halt the SP input clock at HM level */
		for (unsigned i = 0; i < sizeof(a512_hwcg) / sizeof(a512_hwcg[0]); i++) {
			g_w(a512_hwcg[i][0], a512_hwcg[i][1]);
		}
		g_w(A5_RBBM_CLOCK_CNTL, 0xAAA8AA00);
		g_w(A5_RBBM_ISDB_CNT, 0x182);
		g_rmw(A5_RBBM_CLOCK_CNTL, 0xFF, 0);     /* the SP input clock on again */
	} else {''')
patch(rpm, '''		g_w(A5_RBBM_CLOCK_CNTL, 0);             /* gpu_hwcg=0: all clocks on (mk_gpuhwcg.py) */
		g_w(A5_RBBM_ISDB_CNT, 0);''', '''		g_w(A5_RBBM_CLOCK_CNTL, 0);             /* gpu_hwcg=0: all clocks on (mk_gpuhwcg.py) */
		g_w(A5_RBBM_ISDB_CNT, 0x180);           /* as KGSL a5xx_hwcg_set(false) (mk_gpuhwcg2.py) */''')
print('ok')
