"""lavender: Wi-Fi power save once the link is up (patch 1268).

The join turned the firmware's station power save off (w_ps_off, from the topaz port) and nothing turned it on
again: the radio listened all the time. Measured on battery with the screen off (lv:chg off, 8 min): 383 mA with
Wi-Fi and Bluetooth, 320 mA with wifi=0 bt=0. Now, when the join has finished (keys installed, or an open
network authorized), the station power save is set as Linux ath10k does for a managed interface
(ath10k_mac_vif_setup_ps / recalc_ps_*): STA_POWERSAVE_PARAM (0x9002, TLV 0x6d) rx wake policy = wake (0),
tx wake threshold = always (1), ps-poll count = no max (0), inactivity time = N ms; then STA_POWERSAVE_MODE
(0x9001) = enabled (1). The firmware then sleeps between beacons and wakes for traffic the AP announces.

boot-arg lv_wlan_ps: 0 = off as before, 1 = on with 200 ms inactivity (default), larger = that many ms.

usage: python mk_wlanps.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static bool
w_ps_off(void)
{
	uint8_t m[12], *p = wmi_put_tlv(m, TAG_STA_PS_MODE, 8);
	p = w_p32(p, 0);
	w_p32(p, 0);
	return wmi_send(CMD_STA_PS_MODE, m, sizeof(m));
}
''', '''static bool
w_ps_off(void)
{
	uint8_t m[12], *p = wmi_put_tlv(m, TAG_STA_PS_MODE, 8);
	p = w_p32(p, 0);
	w_p32(p, 0);
	return wmi_send(CMD_STA_PS_MODE, m, sizeof(m));
}

/* lavender (mk_wlanps.py): station power save after the join, as ath10k sets it; boot-arg lv_wlan_ps */
static bool
w_ps_param(uint32_t param, uint32_t value)
{
	uint8_t m[16], *p = wmi_put_tlv(m, 0x6d, 12);  /* STA_POWERSAVE_PARAM_CMD */
	p = w_p32(p, 0);
	p = w_p32(p, param);
	w_p32(p, value);
	return wmi_send(0x9002, m, sizeof(m));        /* STA_POWERSAVE_PARAM_CMDID */
}

static void
w_ps_on(void)
{
	static int ps = -1;
	if (ps < 0) {
		ps = 1;
		(void)PE_parse_boot_argn("lv_wlan_ps", &ps, sizeof(ps));
	}
	if (ps <= 0) {
		return;
	}
	uint32_t idle_ms = ps > 1 ? (uint32_t)ps : 200;
	bool ok = w_ps_param(0, 0);             /* rx wake policy: wake */
	ok = w_ps_param(1, 1) && ok;            /* tx wake threshold: always */
	ok = w_ps_param(2, 0) && ok;            /* ps-poll count: no max */
	ok = w_ps_param(3, idle_ms) && ok;      /* inactivity time, ms */
	uint8_t m[12], *p = wmi_put_tlv(m, TAG_STA_PS_MODE, 8);
	p = w_p32(p, 0);
	w_p32(p, 1);                            /* enabled */
	ok = wmi_send(CMD_STA_PS_MODE, m, sizeof(m)) && ok;
	LOG("t=%u ms: Wi-Fi power save on, %u ms inactivity: %s", g_ms, idle_ms, ok ? "sent" : "NOT sent");
}
''')
sub('''		w_peer_param(PEER_PARAM_AUTHORIZE, 1);
		s_ptk_set = true;''', '''		w_peer_param(PEER_PARAM_AUTHORIZE, 1);
		s_ptk_set = true;
		w_ps_on();                              /* lavender: mk_wlanps.py */''')
sub('''		if (!s_rsn) {
			w_peer_param(PEER_PARAM_AUTHORIZE, 1);
			s_state = S_4WAY;                   /* (teardown order) */''', '''		if (!s_rsn) {
			w_peer_param(PEER_PARAM_AUTHORIZE, 1);
			w_ps_on();                          /* lavender: mk_wlanps.py */
			s_state = S_4WAY;                   /* (teardown order) */''')
open(path, 'w', newline='\n').write(s)
print('ok')
