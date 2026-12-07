"""lavender: what keeps the modem DSP awake with the WLAN firmware in mission mode (patch 1288, tests).

RPM master stats (1286/1287): the modem (MPSS) power-collapses about once a second (LTE paging) up to and including
modem_wlfw=7 (wlan_cfg sent) and never again once WLAN_MODE mission is sent - with wifi=1 and with wifi=0 (no
copy engines, no WMI at all). Knobs to find the cause:
  lv_wlan_vdevps=1   station power save on vdev 0 right after VDEV_CREATE (ath10k_mac_vif_setup_ps: a vdev that is
                     not started gets PS on, "firmware consumes more power than necessary if PS is disabled");
  lv_wlan_pset1..3   extra PDEV_SET_PARAM after idle_ps_config, (param << 16) | value, e.g. 0x350001 =
                     POWER_COLLAPSE_ENABLE 1, 0x190001 = DSLEEP_ENABLE 1;
  lv_wlan_nomission  with wifi=0 the firmware is not put into mission mode (nothing uses it): 1 = default;
  lv_wlan_suspend=N  test only: N s after the radio is ready, WMI_PDEV_SUSPEND (0x11001, TLV 0x73, opt 1) - does
                     the modem sleep once the firmware is suspended? (Wi-Fi does not work after it.)

usage: python mk_wlanidle.py XNU_TREE   (after mk_wlfwstage.py)
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''			bool pok = wmi_send(0x4003, pm, sizeof(pm));       /* PDEV_SET_PARAM_CMDID */
			LOG("t=%u ms: Wi-Fi pdev idle power save: %s", g_ms, pok ? "sent" : "NOT sent");
		}
	}
''', '''			bool pok = wmi_send(0x4003, pm, sizeof(pm));       /* PDEV_SET_PARAM_CMDID */
			LOG("t=%u ms: Wi-Fi pdev idle power save: %s", g_ms, pok ? "sent" : "NOT sent");
		}
		/* lavender (mk_wlanidle.py): more pdev parameters for tests, lv_wlan_pset1..3 = (param << 16) | value */
		static const char *const pk[] = { "lv_wlan_pset1", "lv_wlan_pset2", "lv_wlan_pset3" };
		for (unsigned i = 0; i < 3; i++) {
			uint32_t pv = 0;
			if (!PE_parse_boot_argn(pk[i], &pv, sizeof(pv)) || pv == 0) {
				continue;
			}
			uint8_t pm[16], *pc = wmi_put_tlv(pm, 0x52, 12);
			pc = put32(pc, 0);
			pc = put32(pc, pv >> 16);
			put32(pc, pv & 0xffff);
			bool pok = wmi_send(0x4003, pm, sizeof(pm));
			LOG("t=%u ms: Wi-Fi pdev param %#x = %u: %s", g_ms, pv >> 16, pv & 0xffff, pok ? "sent" : "NOT sent");
		}
	}
''')
sub('''	bool b = wmi_send(CMD_VDEV_CREATE, v, sizeof(v));
	scanning = scan_send_start();''', '''	bool b = wmi_send(CMD_VDEV_CREATE, v, sizeof(v));
	{
		/* lavender (mk_wlanidle.py): power save on the vdev that is not started (ath10k); lv_wlan_vdevps */
		uint32_t vps = 0;
		(void)PE_parse_boot_argn("lv_wlan_vdevps", &vps, sizeof(vps));
		if (vps != 0) {
			uint8_t pm[12], *pc = wmi_put_tlv(pm, 0x6c, 8);   /* STA_POWERSAVE_MODE_CMD */
			pc = put32(pc, 0);
			put32(pc, 1);                                     /* enabled */
			bool pok = wmi_send(0x9001, pm, sizeof(pm));
			LOG("t=%u ms: Wi-Fi power save on the idle vdev: %s", g_ms, pok ? "sent" : "NOT sent");
		}
	}
	scanning = scan_send_start();''')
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
sub('''	if (api_ready) {
		w_join_poll();
		w_tx_pump();
	}''', '''	if (api_ready) {
		w_join_poll();
		w_tx_pump();
		/* lavender (mk_wlanidle.py): test - suspend the firmware's pdev N s after ready; lv_wlan_suspend */
		static uint32_t susp_s = 0xffffffffu, susp_at;
		if (susp_s == 0xffffffffu) {
			susp_s = 0;
			(void)PE_parse_boot_argn("lv_wlan_suspend", &susp_s, sizeof(susp_s));
			susp_at = susp_s ? g_ms + susp_s * 1000 : 0;
		}
		if (susp_at != 0 && g_ms >= susp_at) {
			susp_at = 0;
			uint8_t pm[12], *pc = wmi_put_tlv(pm, 0x73, 8);   /* PDEV_SUSPEND_CMD */
			pc = put32(pc, 0);
			put32(pc, 1);                                     /* WMI_PDEV_SUSPEND */
			bool pok = wmi_send(0x11001, pm, sizeof(pm));
			LOG("t=%u ms: Wi-Fi pdev suspend (test, lv_wlan_suspend): %s", g_ms, pok ? "sent" : "NOT sent");
		}
	}''')
open(path, 'w', newline='\n').write(s)
print('ok')
