"""lavender: GPU at this chip's stock top clock, 647 MHz, by default (patch 1179, PLAN S4).

Found 2026-11-29 (GPU-PLAN): with every GPU block clocked all the time (gpu_hwcg=0) the GPU on CX's 848 mV
(the RPM's ceiling, one phase) held 620 MHz but stopped at 635 (cj1) and 647 (bu1, ch1). With clock gating
on for every block group but TP (gpu_hwcg_mask 0x7fd, xnu 1178) it ran 635 (cs1) and 647 MHz (ct1) fixed
through two benches each, and the governor 300 <-> 647 (cu1, ...). Gating TP together with SP and UCHE froze
the phone (cl1, full mask: ch1, ck1); TP gating alone cost frames in Settings (co1).
Now:
  gpu_hwcg_mask  default 0x7fd (all groups but TP); 0x7ff gates TP too (the old full table)
  lv_gpu_hi      default 647 when gating is on; with gpu_hwcg=0 the default stays 588 (an ungated GPU does
                 not hold 635+); any value 301..647 by hand

usage: python mk_gpu647.py XNU_TREE   (after mk_gpuhwcgmask.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rpm = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(rpm, '''static uint32_t lv_gpu_hi_mhz = 588;            /* lv_gpu_hi: the governor's top clock */''',
      '''static uint32_t lv_gpu_hi_mhz = 647;            /* lv_gpu_hi: the governor's top clock (mk_gpu647.py) */''')
patch(rpm, '''	if (lv_gpu_hi_mhz <= 300 || lv_gpu_hi_mhz > 647) {
		lv_gpu_hi_mhz = 588;            /* (this chip's bin, fuse 0x7841a0: 0x87, ends at 647 MHz; 647 does not hold: bu1) */
	}''', '''	{
		uint32_t gated = 1;             /* mk_gpu647.py: 647 MHz holds only with clock gating (ct1; ungated: bu1, cj1) */
		PE_parse_boot_argn("gpu_hwcg", &gated, sizeof(gated));
		if (gated == 0 && !PE_parse_boot_argn("lv_gpu_hi", &lv_gpu_hi_mhz, sizeof(lv_gpu_hi_mhz))) {
			lv_gpu_hi_mhz = 588;
		}
	}
	if (lv_gpu_hi_mhz <= 300 || lv_gpu_hi_mhz > 647) {
		lv_gpu_hi_mhz = 647;            /* this chip's bin (fuse 0x7841a0: 0x87) ends at 647 MHz */
	}''')
patch(rpm, '''		uint32_t mask = 0x7ff;          /* gpu_hwcg_mask (mk_gpuhwcgmask.py): the blocks that gate */''',
      '''		uint32_t mask = 0x7fd;          /* gpu_hwcg_mask (mk_gpuhwcgmask.py): all but TP (mk_gpu647.py) */''')
print('ok')
