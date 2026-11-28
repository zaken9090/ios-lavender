"""lavender: GPU clock gating by block, to find the block whose gating hangs (patch 1178, PLAN S4).

With gating on (gpu_hwcg=1) the GPU hangs about once a boot (1140; again ck1 with KGSL's sequence, which
did not help). With it off every block is clocked all the time: more current and heat, and the GPU stops
at 635 MHz on the 848 mV the RPM gives CX. To gate all blocks but the bad one, the a512_hwcg table is split
into groups by the register's block, and boot-arg gpu_hwcg_mask picks the groups that gate (the others get
0, as with gating off):
  bit 0 SP   (CNTL/CNTL2/HYST/DELAY_SP0/1)          bit 5 RAC  (CNTL/CNTL2/HYST/DELAY_RAC)
  bit 1 TP   (CNTL/CNTL2/CNTL3/HYST*/DELAY*_TP0/1)  bit 6 TSE_RAS_RBBM (CNTL/HYST/DELAY)
  bit 2 UCHE (CNTL..CNTL4/HYST/DELAY_UCHE)          bit 7 GPC  (MODE/HYST/DELAY)
  bit 3 RB   (CNTL/CNTL2_RB0/1)                     bit 8 VFD  (MODE/HYST/DELAY)
  bit 4 CCU  (CNTL_CCU0/1, HYST_RB_CCU0/1,          bit 9 HLSQ (DELAY_HLSQ)
              DELAY_RB_CCU_L1_0/1)                  bit 10 top level: RBBM_CLOCK_CNTL 0xAAA8AA00,
                                                           ISDB_CNT 0x182 (else 0 / 0)
Default 0x7ff = all (the same as before). Only read when gpu_hwcg=1. The kernel log says which groups gate.

usage: python mk_gpuhwcgmask.py XNU_TREE   (after mk_gpupll.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rpm = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(rpm, '''static inline void g_w(uint32_t reg, uint32_t v) { lv_w(lv_gpu, reg * 4, v); }
''', '''static inline void g_w(uint32_t reg, uint32_t v) { lv_w(lv_gpu, reg * 4, v); }

/* lavender (mk_gpuhwcgmask.py): the gpu_hwcg_mask bit of an a512_hwcg register's block */
static unsigned
a512_hwcg_group(uint32_t reg)
{
	switch (reg) {
	case 0x68: case 0x69: case 0x6c: case 0x6d: case 0x70: case 0x71: case 0x74: case 0x75:
		return 0;                       /* SP */
	case 0x4a: case 0x4b: case 0x4e: case 0x4f: case 0x52: case 0x53: case 0xb0: case 0xb1: case 0xb4:
	case 0xb5: case 0xb8: case 0xb9: case 0xa4: case 0xa5: case 0xa8: case 0xa9: case 0xac: case 0xad:
		return 1;                       /* TP */
	case 0x5a: case 0x5b: case 0x5c: case 0x5d: case 0x5e: case 0x5f:
		return 2;                       /* UCHE */
	case 0x78: case 0x79: case 0x7c: case 0x7d:
		return 3;                       /* RB */
	case 0x82: case 0x83: case 0x86: case 0x87: case 0x8c: case 0x8d:
		return 4;                       /* CCU */
	case 0x8a: case 0x8b: case 0x80: case 0x81:
		return 5;                       /* RAC */
	case 0x63: case 0x64: case 0x65:
		return 6;                       /* TSE_RAS_RBBM */
	case 0x60: case 0x62: case 0x61:
		return 7;                       /* GPC */
	case 0x91: case 0x90: case 0x92:
		return 8;                       /* VFD */
	default:
		return 9;                       /* HLSQ (0x66) */
	}
}
''')
patch(rpm, '''	if (hwcg != 0) {
		for (unsigned i = 0; i < sizeof(a512_hwcg) / sizeof(a512_hwcg[0]); i++) {
			g_w(a512_hwcg[i][0], a512_hwcg[i][1]);
		}
		g_w(A5_RBBM_CLOCK_CNTL, 0xAAA8AA00);
		g_w(A5_RBBM_ISDB_CNT, 0x182);
	} else {''', '''	if (hwcg != 0) {
		uint32_t mask = 0x7ff;          /* gpu_hwcg_mask (mk_gpuhwcgmask.py): the blocks that gate */
		PE_parse_boot_argn("gpu_hwcg_mask", &mask, sizeof(mask));
		for (unsigned i = 0; i < sizeof(a512_hwcg) / sizeof(a512_hwcg[0]); i++) {
			g_w(a512_hwcg[i][0], (mask >> a512_hwcg_group(a512_hwcg[i][0])) & 1 ? a512_hwcg[i][1] : 0);
		}
		g_w(A5_RBBM_CLOCK_CNTL, mask & (1u << 10) ? 0xAAA8AA00 : 0);
		g_w(A5_RBBM_ISDB_CNT, mask & (1u << 10) ? 0x182 : 0);
		static bool said;
		if (!said) {
			said = true;
			LOG("LVGPU hwcg mask %#x:%s%s%s%s%s%s%s%s%s%s%s", mask, mask & 1 ? " SP" : "", mask & 2 ? " TP" : "",
			    mask & 4 ? " UCHE" : "", mask & 8 ? " RB" : "", mask & 16 ? " CCU" : "", mask & 32 ? " RAC" : "",
			    mask & 64 ? " TSE_RAS" : "", mask & 128 ? " GPC" : "", mask & 256 ? " VFD" : "",
			    mask & 512 ? " HLSQ" : "", mask & 1024 ? " top" : "");
		}
	} else {''')
print('ok')
