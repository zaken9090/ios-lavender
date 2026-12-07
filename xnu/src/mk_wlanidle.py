"""lavender: with wifi=0 the WLAN firmware is not put into mission mode (patch 1288).

RPM master stats (1286): the modem DSP (MPSS) power-collapses about once a second (LTE paging) up to modem_wlfw=7
(wlan_cfg sent, runs ms4/ms6/ms7) and never again once WLAN_MODE mission is sent (ms1, ms2) - with wifi=1 and with
wifi=0, where nothing (no copy engines, no WMI) uses the firmware. With wifi=0 it now stops after wlan_cfg: run wi3
has the modem active in 2 of 104 s instead of ~all.

With wifi=1 the cause is still open. Tried, no change (MPSS active ~98 % of the seconds), knobs removed again:
station PS on the idle vdev right after VDEV_CREATE (wi1), PDEV_PARAM_POWER_COLLAPSE_ENABLE 0x35 = 1 (wi2),
WMI_PDEV_SUSPEND after the first scan (wi6), no RPM qdss vote (modem_qdss=0, wq1: the modem boots fine without it).

boot-arg lv_wlan_nomission: 1 = default, 0 = mission mode even with wifi=0.

usage: python mk_wlanidle.py XNU_TREE   (after mk_wlfwstage.py)
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		if (w_stop_at(7, "wlan_cfg")) {                  /* lavender: mk_wlfwstage.py */
			break;
		}''', '''		if (w_stop_at(7, "wlan_cfg")) {                  /* lavender: mk_wlfwstage.py */
			break;
		}
		{
			/* lavender (mk_wlanidle.py): with wifi=0 nothing uses the firmware; in mission it keeps the modem awake */
			uint32_t nm = 1;
			(void)PE_parse_boot_argn("lv_wlan_nomission", &nm, sizeof(nm));
			if (nm != 0 && !wifi_enabled()) {
				LOG("wlfw: wifi=0: firmware left before mission mode (lv_wlan_nomission)");
				w_step = "ready, not in mission (wifi=0)";
				break;
			}
		}''')
open(path, 'w', newline='\n').write(s)
print('ok')
