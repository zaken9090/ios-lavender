"""lavender: the Wi-Fi firmware's idle power save, as ath10k_start() turns it on (patch 1272).

Measured on battery, screen off, panel asleep, DRAM 200 MHz: 865 mW with Wi-Fi up and not joined, 749 mW with
wifi=0 - about 116 mW for a radio that does nothing (no join, 2-3 scans a boot). Station power save on the not
started vdev changed nothing (1270, removed). ath10k_start() (mac.c) sets the pdev parameter idle_ps_config = 1
on every start; the topaz port never did. Now: PDEV_SET_PARAM (0x4003, TLV 0x52: pdev 0, param, value) with
WMI_TLV_PDEV_PARAM_IDLE_PS_CONFIG (0x2c) = 1, before the channel list and the first scan.

boot-arg lv_wlan_idlepdev: 1 = on (default), 0 = off as before.

usage: python mk_wlanidlepdev.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	if (scan_started) {
		return;
	}
	scan_started = true;
''', '''	if (scan_started) {
		return;
	}
	scan_started = true;
	{
		/* lavender (mk_wlanidlepdev.py): idle power save of the firmware, as ath10k_start(); lv_wlan_idlepdev */
		uint32_t on = 1;
		(void)PE_parse_boot_argn("lv_wlan_idlepdev", &on, sizeof(on));
		if (on != 0) {
			uint8_t pm[16], *pc = wmi_put_tlv(pm, 0x52, 12);   /* PDEV_SET_PARAM_CMD */
			pc = put32(pc, 0);
			pc = put32(pc, 0x2c);                             /* WMI_TLV_PDEV_PARAM_IDLE_PS_CONFIG */
			put32(pc, 1);
			bool pok = wmi_send(0x4003, pm, sizeof(pm));       /* PDEV_SET_PARAM_CMDID */
			LOG("t=%u ms: Wi-Fi pdev idle power save: %s", g_ms, pok ? "sent" : "NOT sent");
		}
	}
''')
open(path, 'w', newline='\n').write(s)
print('ok')
