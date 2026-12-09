"""lavender: only a deauth / disassoc sent to this station ends its link (patch 1334).

Idle and joined, the phone lost Wi-Fi after 4-7 minutes in 8 of 11 long runs (look1x, va5, pv0, pv7, pw1b,
pl1, pl0, plp: "the AP ended the link, reason 3" or 6), the WLAN firmware restarted within 4 ms and Wi-Fi
stayed dead until the next boot. The station was not silent (a frame every ~10 s, run wk0). The handler
checked only that the frame came from the joined access point, not whom it was for: the firmware also hands
up the access point's deauth / disassoc frames to OTHER stations of the network (one that left: reason 3;
one it no longer knows: reason 6), and each of them tore this link down. Now the receiver address must be
this station's or broadcast; others are counted and logged (the first 8, then every 64th).

Diagnostics, both default 0:
  lv_wlan_deauth_any=1  the old behaviour (any frame from the access point ends the link);
  lv_wlan_deauth_ms=N   when a link is ended that way, wait N ms before vdev down / peer delete / vdev stop
                        (tells whether the firmware falls by itself or on those commands).
  lv_wlan_deauth_test=N the first management frame from the access point that arrives N s or more after the
                        join is taken as a deauth for this station (once a boot): the same path, at will.

usage: python mk_wlandeauth.py XNU_TREE   (after mk_mixvp.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static void
w_assoc_mgmt_rx(const uint8_t *f, uint32_t len)
{
''', '''/* lavender (mk_wlandeauth.py): boot-args lv_wlan_deauth_any, lv_wlan_deauth_ms (diagnostics) */
static uint32_t s_deauth_at;

static uint32_t
w_deauth_arg(const char *name)
{
	uint32_t v = 0;
	(void)PE_parse_boot_argn(name, &v, sizeof(v));
	return v;
}

static void
w_assoc_mgmt_rx(const uint8_t *f, uint32_t len)
{
''')

sub('''	uint8_t fc = f[0];
	uint16_t v = (uint16_t)(f[24] | f[25] << 8);
	if (fc == FC_AUTH && s_state == S_AUTH && len >= 30 && f[26] == 2) {''', '''	uint8_t fc = f[0];
	uint16_t v = (uint16_t)(f[24] | f[25] << 8);
	/* lavender (mk_wlandeauth.py): lv_wlan_deauth_test, a deauth at will (diagnostics) */
	static uint32_t test_s = ~0u, up_ms;
	static bool test_done;
	bool test = false;
	if (test_s == ~0u) {
		test_s = w_deauth_arg("lv_wlan_deauth_test");
	}
	if (s_state != S_UP) {
		up_ms = 0;
	} else if (up_ms == 0) {
		up_ms = g_ms;
	} else if (test_s != 0 && !test_done && g_ms - up_ms >= test_s * 1000) {
		test_done = test = true;
		v = 999;
		LOG("t=%u ms: join: lv_wlan_deauth_test: frame type %#x taken as a deauth for this station", g_ms, fc);
	}
	if (fc == FC_AUTH && s_state == S_AUTH && len >= 30 && f[26] == 2) {''')

sub('''	} else if (fc == FC_DEAUTH || fc == FC_DISASSOC) {
		LOG("t=%u ms: join: the AP ended the link, reason %u (state %u)", g_ms, v, s_state);
		if (s_state == S_UP) {
			w_teardown();
		} else {''', '''	} else if (fc == FC_DEAUTH || fc == FC_DISASSOC || test) {
		static const uint8_t everyone[6] = { 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF };
		static uint32_t any = ~0u, wait_ms, others;
		if (any == ~0u) {
			any = w_deauth_arg("lv_wlan_deauth_any");
			wait_ms = w_deauth_arg("lv_wlan_deauth_ms");
		}
		if (any == 0 && !test && memcmp(f + 4, our_mac, 6) != 0 && memcmp(f + 4, everyone, 6) != 0) {
			/* lavender (mk_wlandeauth.py): the access point ended ANOTHER station's link */
			if (others++ < 8 || others % 64 == 0) {
				LOG("t=%u ms: join: the AP ended another station's link (%02x:%02x:%02x:**:**:**, reason %u): not ours, %u so far",
				    g_ms, f[4], f[5], f[6], v, others);
			}
			return;
		}
		LOG("t=%u ms: join: the AP ended the link, reason %u (state %u)", g_ms, v, s_state);
		if (s_state == S_UP && wait_ms != 0) {
			s_deauth_at = g_ms + wait_ms;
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
	if (s_deauth_at != 0 && g_ms >= s_deauth_at) {          /* lavender (mk_wlandeauth.py) */
		s_deauth_at = 0;
		if (s_state == S_UP) {
			LOG("t=%u ms: join: tearing the ended link down now (lv_wlan_deauth_ms)", g_ms);
			w_teardown();
		}
	}
''')
open(path, 'w', newline='\n').write(s)
print('mk_wlandeauth: ok')
