"""lavender: the steps that end a joined link, in an order the firmware survives (patch 1336).

Ending a link that was up (the access point's deauth, a peer kickout, a leave) sent VDEV_DOWN, PEER_DELETE and
VDEV_STOP one after another, and the WLAN firmware restarted 4 ms later, every time (runs dt2, dt3 with
lv_wlan_deauth_test: from the receive path and 3 s later from the poll alike). The steps are now a sequence
that may wait between commands, boot-arg lv_wlan_td (a number, its decimal digits are the steps):

  1 VDEV_DOWN   2 PEER_DELETE   3 VDEV_STOP   4 PEER_FLUSH_TIDS   5 the keys removed
  6 station power save off      9 wait 100 ms

A join asked while the steps of the last link are still running starts when they are done. VDEV_STOPPED and
the peer events are logged for 2 s after the steps began.

usage: python mk_wlanteardown.py XNU_TREE   (after mk_wlanrecover.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()

DEFAULT = '123'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''			w_install_key(true, gtk_idx, s_group_cipher == 2 ? WMI_CIPHER_TKIP : WMI_CIPHER_CCMP, gtk, gtk_len);
''', '''			w_install_key(true, gtk_idx, s_group_cipher == 2 ? WMI_CIPHER_TKIP : WMI_CIPHER_CCMP, gtk, gtk_len);
			s_gtk_idx = gtk_idx;                /* lavender: mk_wlanteardown.py */
''')

sub('''static void
w_teardown(void)
{
	if (s_state >= S_START) {
		if (s_state >= S_4WAY) {
			w_vdev_simple(CMD_VDEV_DOWN, TAG_VDEV_DOWN);
		}
		if (s_state >= S_AUTH) {
			w_peer(CMD_PEER_DELETE, TAG_PEER_DELETE, false);
		}
		w_vdev_simple(CMD_VDEV_STOP, TAG_VDEV_STOP);
	}
''', '''/* lavender (mk_wlanteardown.py): the steps that end a link, boot-arg lv_wlan_td */
static char td_seq[16] = "''' + DEFAULT + '''";
static const char *td_p;                        /* the next step; NULL: none running */
static uint32_t td_at, td_log_until;
static enum sta_state td_from;

static void
td_run(void)
{
	while (td_p != NULL && *td_p != 0) {
		char c = *td_p++;
		bool ok = true;
		if (c == '1' && td_from >= S_4WAY) {
			ok = w_vdev_simple(CMD_VDEV_DOWN, TAG_VDEV_DOWN);
		} else if (c == '2' && td_from >= S_AUTH) {
			ok = w_peer(CMD_PEER_DELETE, TAG_PEER_DELETE, false);
		} else if (c == '3') {
			ok = w_vdev_simple(CMD_VDEV_STOP, TAG_VDEV_STOP);
		} else if (c == '4' && td_from >= S_AUTH) {
			uint8_t m[4 + 16] = {}, *p = wmi_put_tlv(m, 0x63, 16);   /* PEER_FLUSH_TIDS_CMD */
			p = w_p32(p, 0);
			p = w_pmac(p, s_bssid);
			w_p32(p, 0xFFFFFFFF);
			ok = wmi_send(0x6003, m, sizeof(m));
		} else if (c == '5' && td_from == S_UP) {
			static const uint8_t none[4] = {};
			ok = w_install_key(false, 0, 0, none, 0);
			ok = w_install_key(true, s_gtk_idx, 0, none, 0) && ok;
		} else if (c == '6') {
			w_ps_off();
		} else if (c == '9') {
			td_at = g_ms + 100;
			return;
		}
		if (!ok) {
			LOG("t=%u ms: join: step '%c' of the link's end NOT sent", g_ms, c);
		}
	}
	td_p = NULL;
}

static void
w_teardown(void)
{
	if (s_state >= S_START) {
		static bool parsed;
		if (!parsed) {
			parsed = true;
			uint32_t v = 0;                     /* a number: its decimal digits are the steps */
			if (PE_parse_boot_argn("lv_wlan_td", &v, sizeof(v)) && v != 0) {
				snprintf(td_seq, sizeof(td_seq), "%u", v);
			}
		}
		td_from = s_state;
		td_p = td_seq;
		td_at = 0;
		td_log_until = g_ms + 2000;
		td_run();
	}
''')
sub('''static uint8_t s_ptk[48], s_anonce[32], s_snonce[32], s_group_cipher;
''', '''static uint8_t s_ptk[48], s_anonce[32], s_snonce[32], s_group_cipher;
static uint32_t s_gtk_idx;                      /* lavender: mk_wlanteardown.py */
''')

sub('''	if (s_join_asked && !scanning) {
		s_join_asked = false;
		w_teardown();
		w_join_begin();
		return;
	}
''', '''	if (td_p != NULL && g_ms >= td_at) {                    /* lavender (mk_wlanteardown.py) */
		td_run();
	}
	if (s_join_asked && !scanning && td_p == NULL) {
		if (s_state != S_IDLE) {
			w_teardown();
			if (td_p != NULL) {
				return;                         /* the join starts when the steps are done */
			}
		}
		s_join_asked = false;
		w_join_begin();
		return;
	}
''')

sub('''	next_scan_ms = 0;
	s_deauth_at = 0;
''', '''	next_scan_ms = 0;
	s_deauth_at = 0;
	td_p = NULL;                                /* lavender: mk_wlanteardown.py */
''')

sub('''	case 0x5001:                                /* VDEV_START_RESP */
	case 0x6001:                                /* PEER_STA_KICKOUT */
		w_join_event(id, d + 4, len - 4);
		break;
	default:
		break;
''', '''	case 0x5001:                                /* VDEV_START_RESP */
	case 0x6001:                                /* PEER_STA_KICKOUT */
		w_join_event(id, d + 4, len - 4);
		break;
	default:
		if (g_ms < td_log_until && (id >> 12 == 5 || id >> 12 == 6)) {   /* lavender: mk_wlanteardown.py */
			LOG("t=%u ms: wmi: event %#x%s", g_ms, id, id == 0x5002 ? " (vdev stopped)" : "");
		}
		break;
''')
open(path, 'w', newline='\n').write(s)
print('mk_wlanteardown: ok')
