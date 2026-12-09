"""lavender: the joined station keeps the link alive (patch 1334).

Idle with the screen off, the phone sent nothing for minutes and the access point ended the link (deauth /
disassoc, reason 3 or 6) 215-406 s after the join - in every run that lasted long enough (8 of 8, runs look1x,
va5, pv0, pv7, pw1b, pl1, pl0, plp). Linux has mac80211's idle connection poll (a null frame after 30 s of
silence) and switches the firmware's own keepalive off; qcacld leaves it to the firmware. Here nobody did it.
After the join the firmware now sends a null frame every lv_wlan_keepalive seconds (WMI_STA_KEEPALIVE,
0x1c005, as ath10k_wmi_tlv_op_gen_sta_keepalive builds it; default 30, 0 = off).

lv_wlan_deauth_ms (diagnostics, default 0): when the access point ends the link, wait that long before the
vdev down / peer delete / vdev stop. Every such end was followed within 4 ms by a restart of the WLAN firmware
("pd-mapper: msg 24", "WLFW back on port"), after which Wi-Fi stays dead; the wait tells whether the firmware
falls by itself or on those three commands.

usage: python mk_wlankeep.py XNU_TREE   (after mk_mixvp.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	LOG("t=%u ms: Wi-Fi power save on, %u ms inactivity: %s", g_ms, idle_ms, ok ? "sent" : "NOT sent");
}
''', '''	LOG("t=%u ms: Wi-Fi power save on, %u ms inactivity: %s", g_ms, idle_ms, ok ? "sent" : "NOT sent");
}

/* lavender (mk_wlankeep.py): the firmware's keepalive null frames; boot-args lv_wlan_keepalive, lv_wlan_deauth_ms */
static uint32_t s_deauth_at;

static void
w_keepalive(void)
{
	uint32_t secs = 30;
	(void)PE_parse_boot_argn("lv_wlan_keepalive", &secs, sizeof(secs));
	if (secs == 0) {
		return;
	}
	uint8_t m[4 + 16 + 4 + 16] = {}, *p = wmi_put_tlv(m, 0x7f, 16);     /* STA_KEEPALIVE_CMD */
	p = w_p32(p, 0);                        /* vdev */
	p = w_p32(p, 1);                        /* enabled */
	p = w_p32(p, 1);                        /* method: null frame */
	p = w_p32(p, secs);
	(void)wmi_put_tlv(p, 0x80, 16);         /* STA_KEEPALVE_ARP_RESPONSE: not used by this method */
	bool ok = wmi_send(0x1c005, m, sizeof(m));                          /* STA_KEEPALIVE_CMDID */
	LOG("t=%u ms: Wi-Fi keepalive: a null frame every %u s: %s", g_ms, secs, ok ? "sent" : "NOT sent");
}

static uint32_t
w_deauth_wait(void)
{
	static uint32_t ms = ~0u;
	if (ms == ~0u) {
		ms = 0;
		(void)PE_parse_boot_argn("lv_wlan_deauth_ms", &ms, sizeof(ms));
	}
	return ms;
}
''')

sub('''		w_ps_on();                              /* lavender: mk_wlanps.py */
''', '''		w_ps_on();                              /* lavender: mk_wlanps.py */
		w_keepalive();                          /* lavender: mk_wlankeep.py */
''')
sub('''			w_ps_on();                          /* lavender: mk_wlanps.py */
''', '''			w_ps_on();                          /* lavender: mk_wlanps.py */
			w_keepalive();                      /* lavender: mk_wlankeep.py */
''')

sub('''		LOG("t=%u ms: join: the AP ended the link, reason %u (state %u)", g_ms, v, s_state);
		if (s_state == S_UP) {
			w_teardown();
		} else {''', '''		LOG("t=%u ms: join: the AP ended the link, reason %u (state %u)", g_ms, v, s_state);
		if (s_state == S_UP && w_deauth_wait() != 0) {
			s_deauth_at = g_ms + w_deauth_wait();   /* lavender (mk_wlankeep.py): diagnostics */
		} else if (s_state == S_UP) {
			w_teardown();
		} else {''')

sub('''	if (s_leave_asked) {
		s_leave_asked = false;
		w_teardown();
	}
''', '''	if (s_leave_asked) {
		s_leave_asked = false;
		w_teardown();
	}
	if (s_deauth_at != 0 && g_ms >= s_deauth_at) {          /* lavender (mk_wlankeep.py) */
		s_deauth_at = 0;
		if (s_state == S_UP) {
			LOG("t=%u ms: join: tearing the ended link down now (lv_wlan_deauth_ms)", g_ms);
			w_teardown();
		}
	}
''')
open(path, 'w', newline='\n').write(s)
print('mk_wlankeep: ok')
