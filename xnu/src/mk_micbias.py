"""lavender: the microphone bias at the stock 1.8 V (patch 1469).

The mic path (mk_mic.py) set MICB_1_VAL to 2.6 V. The stock lavender kernel leaves qcom,cdc-micbias-cfilt-mv out of
its device tree, so msm-analog-cdc uses its default, 1.8 V, from the 3.088 V supply (PM660L L7, shared with the USB
PHY). At 2.6 V the bias regulator has ~0.5 V of headroom and passes the supply's noise to the microphones: recorded
movies hiss (2026-12-15 user report). Now lv_mic_bias_mv (default 1800, 1600..2850 in 50 mV steps) sets it, the field
written as Linux does (MICB_1_VAL bits 7:3 = (mV - 1600) / 50).

usage: python mk_micbias.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/TopazAudio.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	LOG("LVMIC: codec reset pulse + defaults + mic bias 2.6 V");''', '''	uint32_t bias_mv = 1800;                /* (mk_micbias.py) the stock kernel's default */
	(void)PE_parse_boot_argn("lv_mic_bias_mv", &bias_mv, sizeof(bias_mv));
	bias_mv = bias_mv < 1600 ? 1600 : bias_mv > 2850 ? 2850 : bias_mv;
	LOG("LVMIC: codec reset pulse + defaults + mic bias %u mV", bias_mv);''')
sub('''	(void)mic_pw(0xF141, 0xA0);''', '''	(void)mic_pw(0xF141, (uint8_t)(((bias_mv - 1600) / 50) << 3));     /* (mk_micbias.py) MICB_1_VAL */''')
open(p, 'w', newline='\n').write(s)
print('mk_micbias: ok')
