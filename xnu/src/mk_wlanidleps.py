"""lavender: Wi-Fi power save on the station vdev while it is not joined (patch 1270).

The vdev is created at the first scan and stays there, not started, until a join; nothing set its power save.
Linux ath10k (mac.c, ath10k_mac_vif_setup_ps): "Firmware doesn't behave nicely and consumes more power than
necessary if PS is disabled on a non-started vdev. Hence force-enable PS for non-running vdevs." Measured on
battery, screen off, panel asleep (lv_panel_sleep=3, 8 min): 267 mA with Wi-Fi on and not joined, 220 mA with
wifi=0. Now, as ath10k does: after VDEV_CREATE the station params (rx wake policy = wake, tx wake threshold =
always, ps-poll count = no max), then STA_POWERSAVE_MODE = enabled; again after a teardown (leave / failed join).
The join itself still turns it off before VDEV_START (w_ps_off) and 1268 turns it on after the keys.

boot-arg lv_wlan_idleps: 1 = on (default), 0 = off as before.

usage: python mk_wlanidleps.py XNU_TREE   (after mk_wlanps.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static void
scan_start(void)
{''', '''/* lavender (mk_wlanidleps.py): power save on the vdev while it is not started, as ath10k; lv_wlan_idleps */
static void
w_idle_ps(const char *why)
{
	static int on = -1;
	if (on < 0) {
		on = 1;
		(void)PE_parse_boot_argn("lv_wlan_idleps", &on, sizeof(on));
	}
	if (on <= 0) {
		return;
	}
	static const uint32_t pv[3][2] = { { 0, 0 }, { 1, 1 }, { 2, 0 } };   /* rx wake, tx wake always, no ps-poll max */
	bool ok = true;
	for (int i = 0; i < 3; i++) {
		uint8_t m[16], *p = wmi_put_tlv(m, 0x6d, 12);                    /* STA_POWERSAVE_PARAM_CMD */
		p = put32(p, 0);
		p = put32(p, pv[i][0]);
		put32(p, pv[i][1]);
		ok = wmi_send(0x9002, m, sizeof(m)) && ok;
	}
	uint8_t m[12], *p = wmi_put_tlv(m, 0x6c, 8);                         /* STA_POWERSAVE_MODE_CMD */
	p = put32(p, 0);
	put32(p, 1);                                                         /* enabled */
	ok = wmi_send(0x9001, m, sizeof(m)) && ok;
	LOG("t=%u ms: Wi-Fi idle power save (%s): %s", g_ms, why, ok ? "sent" : "NOT sent");
}

static void
scan_start(void)
{''')
sub('''	bool b = wmi_send(CMD_VDEV_CREATE, v, sizeof(v));
''', '''	bool b = wmi_send(CMD_VDEV_CREATE, v, sizeof(v));
	if (b) {
		w_idle_ps("vdev created");              /* lavender: mk_wlanidleps.py */
	}
''')
sub('''	s_state = S_IDLE;
	s_ptk_set = false;
}''', '''	bool was = s_state >= S_START;
	s_state = S_IDLE;
	s_ptk_set = false;
	if (was) {
		w_idle_ps("vdev stopped");              /* lavender: mk_wlanidleps.py */
	}
}''')
open(path, 'w', newline='\n').write(s)
print('ok')
