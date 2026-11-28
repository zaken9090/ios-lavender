"""lavender: the GPU governor's top clock back to 588 MHz by default; 647 by hand only (patch 1183).

1179 made 300 <-> 647 MHz the default (with clock gating on for all groups but TP). Over the next boots
647 MHz was not reliable on the 848 mV the RPM gives CX (the chip's fuses ask 925 mV at 647):
  - pg3, da1, ea3 (3 of ~12 boots): the GPU hung, the first time always at 647 MHz; after it the GPU kept
    hanging now and then even with 1182's fallback (gating off, 588 MHz);
  - pg5: no hang, but the blur under the dock and in the App Library turned to coloured noise after a few
    minutes of scrolling at 647 MHz (the ALU computing garbage; icons and text right).
At 588 MHz with the same gating (cr1, cr2, ea1) no hang and no noise. So the default top clock is 588 MHz
again; lv_gpu_hi=647 (or any 301..647) by hand. Gating (mask 0x7fd) and 1182's fallback stay.

usage: python mk_gpu588.py XNU_TREE   (after mk_gpusafe.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rpm = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(rpm, '''static uint32_t lv_gpu_hi_mhz = 647;            /* lv_gpu_hi: the governor's top clock (mk_gpu647.py) */''',
      '''static uint32_t lv_gpu_hi_mhz = 588;            /* lv_gpu_hi: the governor's top clock (mk_gpu588.py: 647 by hand) */''')
patch(rpm, '''	if (lv_gpu_hi_mhz <= 300 || lv_gpu_hi_mhz > 647) {
		lv_gpu_hi_mhz = 647;            /* this chip's bin (fuse 0x7841a0: 0x87) ends at 647 MHz */
	}''', '''	if (lv_gpu_hi_mhz <= 300 || lv_gpu_hi_mhz > 647) {
		lv_gpu_hi_mhz = 588;            /* mk_gpu588.py: 647 hangs / computes noise on 848 mV now and then */
	}''')
print('ok')
