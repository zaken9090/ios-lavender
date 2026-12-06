"""lavender: more modem_wlfw stop points, to find what keeps the modem awake (patch 1287).

RPM master stats (1286) show the modem DSP (MPSS) power-collapsing about once a second (LTE paging) with
modem_wlfw=0 (run ms3) and modem_wlfw=4 (ms4), and never again once the WLAN firmware is in mission mode, even with
wifi=0 (no copy engines, no WMI). Stop points between msa_ready (4) and mission (9):
  5 = after cap (no board data), 6 = at FW_READY (no wlan_cfg), 7 = after wlan_cfg (no wlan_mode).

usage: python mk_wlfwstage.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		} else if (msg == WLFW_FW_READY_IND) {
			w_fw_ready = true;
			LOG("t=%u ms: *** WLAN FIRMWARE READY ***", g_ms);
			if (wm_new(&m, WLFW_WLAN_CFG)) {''', '''		} else if (msg == WLFW_FW_READY_IND) {
			w_fw_ready = true;
			LOG("t=%u ms: *** WLAN FIRMWARE READY ***", g_ms);
			if (w_stop_at(6, "FW_READY")) {          /* lavender: mk_wlfwstage.py */
				return;
			}
			if (wm_new(&m, WLFW_WLAN_CFG)) {''')
sub('''		w_cap_done = true;
		w_step = "waiting MSA_READY ind";
		w_start_bdf();''', '''		if (w_stop_at(5, "cap")) {                   /* lavender: mk_wlfwstage.py */
			break;
		}
		w_cap_done = true;
		w_step = "waiting MSA_READY ind";
		w_start_bdf();''')
sub('''		LOG("wlfw: wlan_cfg %s err %u", ok ? "ok" : "FAILED", err);
		if (ok && wm_new(&m, WLFW_WLAN_MODE)) {''', '''		LOG("wlfw: wlan_cfg %s err %u", ok ? "ok" : "FAILED", err);
		if (w_stop_at(7, "wlan_cfg")) {                  /* lavender: mk_wlfwstage.py */
			break;
		}
		if (ok && wm_new(&m, WLFW_WLAN_MODE)) {''')
open(path, 'w', newline='\n').write(s)
print('ok')
