"""lavender: the joined station keeps the link alive (patch 1334).

Idle with the screen off, the access point ended the link (deauth / disassoc to this station, reason 3 or 6)
215-406 s after the join in 9 of 12 long runs (look1x, va5, pv0, pv7, pw1b, pl1, pl0, plp, wk2). With
lv_wlan_stat=1 the runs differ in one thing: iOS sent a frame every <= 12 s where the link lived (wk0, wk1) and
was silent for 66, 89 and then 105 s where it died (wk2; reason 6 = the access point had already forgotten the
station when its next frame came). Linux has mac80211's idle connection poll (a null frame after 30 s of
silence) and switches the firmware's own keepalive off; qcacld leaves it to the firmware. Here nobody did it.
After the join the firmware now sends a null frame every lv_wlan_keepalive seconds (WMI_STA_KEEPALIVE,
0x1c005, as ath10k_wmi_tlv_op_gen_sta_keepalive builds it; default 30, 0 = off).

lv_wlan_deauth_ms (diagnostics, default 0): when the access point ends the link, wait that long before the
vdev down / peer delete / vdev stop. Every such end was followed within 4 ms by a restart of the WLAN firmware
("pd-mapper: msg 24", "WLFW back on port"), after which Wi-Fi stays dead; the wait tells whether the firmware
falls by itself or on those three commands.

lv_wlan_deauth_test=N (diagnostics, default 0): N s after the join a deauth with reason 999 is made up from
the next frame of the access point, once a boot: the same path at will, from the receive path.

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

sub('''static void w_assoc_mgmt_rx(const uint8_t *f, uint32_t len);
''', '''static void w_assoc_mgmt_rx(const uint8_t *f, uint32_t len);
static void w_deauth_test(const uint8_t *f, uint32_t len);       /* lavender: mk_wlankeep.py */
''')
sub('''	flen = MIN(hdr[4], flen);
	if (flen >= 24 && (f[0] & 0x0C) == 0 && (f[0] >> 4) != 8 && (f[0] >> 4) != 5) {
''', '''	flen = MIN(hdr[4], flen);
	w_deauth_test(f, flen);                     /* lavender: mk_wlankeep.py */
	if (flen >= 24 && (f[0] & 0x0C) == 0 && (f[0] >> 4) != 8 && (f[0] >> 4) != 5) {
''')
sub('''		return;                                 /* data frames only */
	}
''', '''		return;                                 /* data frames only */
	}
	w_deauth_test(f, len);                      /* lavender: mk_wlankeep.py */
''')
sub('''static void
w_assoc_mgmt_rx(const uint8_t *f, uint32_t len)
{
''', '''/* lavender (mk_wlankeep.py): boot-arg lv_wlan_deauth_test, a deauth at will (diagnostics) */
static void
w_deauth_test(const uint8_t *f, uint32_t len)
{
	static uint32_t test_s = ~0u, up_ms;
	static bool done;
	if (test_s == ~0u) {
		test_s = 0;
		(void)PE_parse_boot_argn("lv_wlan_deauth_test", &test_s, sizeof(test_s));
	}
	if (test_s == 0 || done) {
		return;
	}
	if (s_state != S_UP) {
		up_ms = 0;
		return;
	}
	if (len < 24 || memcmp(f + 10, s_bssid, 6) != 0) {
		return;
	}
	if (up_ms == 0) {
		up_ms = g_ms;
	} else if (g_ms - up_ms >= test_s * 1000) {
		uint8_t d[26];
		done = true;
		memcpy(d, f, 24);
		d[0] = FC_DEAUTH;
		d[24] = 0xE7;
		d[25] = 0x03;
		LOG("t=%u ms: join: lv_wlan_deauth_test: a deauth made up from a frame of type %#x", g_ms, f[0]);
		w_assoc_mgmt_rx(d, sizeof(d));
	}
}

static void
w_assoc_mgmt_rx(const uint8_t *f, uint32_t len)
{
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
