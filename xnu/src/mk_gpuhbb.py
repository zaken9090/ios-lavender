"""lavender: the UCHE's highest-bank-bit field the same as Mesa's TP and RB (patch 1187, GPU hangs).

The rare GPU hangs stop the CP at the WFI after the UCHE invalidate at the start of each command buffer,
and whole-phone freezes come in the same scenes. Our a5_hw_init writes, as KGSL does from the stock DT
(qcom,highest-bank-bit = 14 -> field 1): TPL1_MODE_CNTL 1 << 7, RB_MODE_CNTL 1 << 1,
UCHE_DBG_ECO_CNTL_2 1. But Mesa 25.0.7 a5xx writes in every command buffer (fd5_emit_restore)
RB_MODE_CNTL 0x44 and TPL1_MODE_CNTL 0x544, and in the blitter 0x04 / 0x344: field 2 in all of them
(hard-coded values from other devices), and never touches the UCHE's. So the TP and RB swizzle the DDR
banks one way and the UCHE another - the decoded IB1 of every hang has those two writes.
Now the kernel sets all three to the field Mesa uses: lv_gpu_hbb (default 2; 1 = as before, the DT's).

usage: python mk_gpuhbb.py XNU_TREE   (after mk_gpuwatchdog.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rpm = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(rpm, '''	g_w(A5_TPL1_MODE_CNTL, 1u << 7);                /* hbb 1 */
	g_w(A5_RB_MODE_CNTL, 1u << 1);
	g_w(A5_UCHE_DBG_ECO_CNTL_2, 1);
''', '''	{
		/* lavender (mk_gpuhbb.py): the field Mesa's command streams put in TP / RB (2), unless lv_gpu_hbb */
		uint32_t hbb = 2;
		PE_parse_boot_argn("lv_gpu_hbb", &hbb, sizeof(hbb));
		hbb &= 3;
		g_w(A5_TPL1_MODE_CNTL, hbb << 7);
		g_w(A5_RB_MODE_CNTL, hbb << 1);
		g_w(A5_UCHE_DBG_ECO_CNTL_2, hbb);
	}
''')
print('ok')
