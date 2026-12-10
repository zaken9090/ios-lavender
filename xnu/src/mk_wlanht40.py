r"""lavender: a 40 MHz channel when the access point runs one (patch 1361).

The station joined in HT20 whatever the access point ran (mk_wlanht.py): 72 Mbit/s on the air with the phone's one
radio chain, ~40 Mbit/s in a speed test. An access point that runs 40 MHz says so in its beacon: HT Capabilities
bit 1 (it can), HT Operation (element 61) a secondary channel - 1 above, 3 below the primary - and "any width" for
its stations (it does).

Now, for such an access point (the join log's "join: the AP:" line, mk_wlanwidthlog.py):
- VDEV_START: the channel's centre is the middle of the pair (primary +-10 MHz), mode 11ng/11na HT40 (7 / 6);
- our HT Capabilities in the association request: + 40 MHz, short GI at 40 MHz, DSSS/CCK in 40 MHz;
- PEER_ASSOC: WMI_TLV_PEER_40MHZ, WMI_RC_CW40_FLAG, the access point's 40 MHz bits, mode HT40;
- Apple80211: the channel carries 40 MHZ and "the other half above" flags, the rate answer is 150 Mbit/s.
An access point on 20 MHz: all as before. Boot-arg lv_wlan_bw=20: never 40 MHz.

The user's router (run wb1210a): "ht cap 0x11ee, operation: primary 2, secondary 1, any width 1" - 40 MHz, channels
2 + 6; the firmware: ht_cap 0x381b (short GI at 20 and 40 MHz).

Measured on it (speedtest.net in Safari, radio bytes a second from the LVW line; 2026-12-10, -48 dBm, 24 networks on
the band): 20 MHz 23.4 Mbit/s in the test (radio 25-29 average, runs wb1210d / wb1210g), 40 MHz 34.9 (radio 31-38
average, peak 49; runs wb1210e / f / h / i / k). Not twice: the access point settles at MCS 4 on 40 MHz (81 Mbit/s)
against MCS 5 on 20 MHz (52 Mbit/s) - mk_wlanrxstat.py.

usage: python mk_wlanht40.py XNU_TREE   (after mk_wlanwidthlog.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''static bool s_ht, s_wmm;
''', '''static bool s_ht, s_wmm;
static int w_ht40_check(void);              /* lavender (mk_wlanht40.py): +1 / -1: the 40 MHz pair's other half, 0: 20 MHz */
extern "C" { int lv_wlan_joined_40; }       /* the join is 40 MHz, the other half above (1) or below (-1) */
''')

sub('''	c = w_p32(c, freq);
	c = w_p32(c, freq);
	c = w_p32(c, 0);
	c = w_p32(c, w_ht_check() ? (freq < 4000 ? 5 : 4) : (freq < 4000 ? 1 : 0));   /* 11ng/11na HT20 : 11g/11a */
''', '''	int sec = w_ht40_check();                   /* lavender (mk_wlanht40.py) */
	c = w_p32(c, freq);
	c = w_p32(c, (uint32_t)((int)freq + 10 * sec));   /* the centre: of a 40 MHz pair, the middle */
	c = w_p32(c, 0);
	c = w_p32(c, sec != 0 ? (freq < 4000 ? 7 : 6) :   /* 11ng/11na HT40 */
	    w_ht_check() ? (freq < 4000 ? 5 : 4) : (freq < 4000 ? 1 : 0));   /* 11ng/11na HT20 : 11g/11a */
''')

sub('''/* ---- HTT data TX (ath10k_htt_tx_64, native wifi) */
''', '''/* lavender (mk_wlanht40.py): 40 MHz when the access point runs it - it can (HT Capabilities bit 1) and does (HT
 * Operation: a secondary channel 1 above / 3 below, any width for its stations). lv_wlan_bw=20: never. */
static int
w_ht40_check(void)
{
	static int bw = -1;
	if (bw < 0) {
		bw = 0;
		(void)PE_parse_boot_argn("lv_wlan_bw", &bw, sizeof(bw));
	}
	if (bw == 20 || !w_ht_check()) {
		return 0;
	}
	const uint8_t *cap = w_find_ie(s_body, s_body_len, 45), *op = w_find_ie(s_body, s_body_len, 61);
	if (cap == NULL || op == NULL || op[1] < 2 || !(cap[2] & 0x02) || !(op[3] & 0x04)) {
		return 0;
	}
	return (op[3] & 3) == 1 ? 1 : (op[3] & 3) == 3 ? -1 : 0;
}

/* ---- HTT data TX (ath10k_htt_tx_64, native wifi) */
''')

sub('''	const uint8_t *ht = w_ht_check() ? w_find_ie(s_body, s_body_len, 45) : NULL;   /* lavender (mk_wlanht.py) */
''', '''	const uint8_t *ht = w_ht_check() ? w_find_ie(s_body, s_body_len, 45) : NULL;   /* lavender (mk_wlanht.py) */
	int sec = ht != NULL ? w_ht40_check() : 0;  /* lavender (mk_wlanht40.py) */
''')
sub('''		htcaps = apcap & 0x002C;
''', '''		htcaps = apcap & (sec != 0 ? 0x106E : 0x002C);   /* (40 MHz: + the width, short GI 40, DSSS/CCK in 40) */
		if (sec != 0) {
			flags |= 0x2000;                    /* WMI_TLV_PEER_40MHZ */
		}
''')
sub('''		rcaps = 0x08 | ((apcap & 0x0020) ? 0x04 : 0);   /* WMI_RC_HT_FLAG | WMI_RC_SGI_FLAG */
''', '''		rcaps = 0x08 | ((apcap & (sec != 0 ? 0x0040 : 0x0020)) ? 0x04 : 0) | (sec != 0 ? 0x02 : 0);
		                                        /* WMI_RC_HT_FLAG | WMI_RC_SGI_FLAG (at that width) | WMI_RC_CW40_FLAG */
''')
sub('''	p = w_p32(p, ht != NULL ? (s_freq < 4000 ? 5 : 4) : (s_freq < 4000 ? 1 : 0));   /* 11ng/11na HT20 : 11g/11a */
	p += 8;
''', '''	p = w_p32(p, sec != 0 ? (s_freq < 4000 ? 7 : 6) :   /* 11ng/11na HT40 */
	    ht != NULL ? (s_freq < 4000 ? 5 : 4) : (s_freq < 4000 ? 1 : 0));   /* 11ng/11na HT20 : 11g/11a */
	p += 8;
''')
sub('''	lv_wlan_joined_ht = ht != NULL;
''', '''	lv_wlan_joined_ht = ht != NULL;
	lv_wlan_joined_40 = sec;
	if (sec != 0) {
		LOG("join: 40 MHz, the other half %s (lv_wlan_bw=20: never)", sec > 0 ? "above" : "below");
	}
''')
sub('''		memcpy(p, htcap, sizeof(htcap));
		p += sizeof(htcap);
''', '''		memcpy(p, htcap, sizeof(htcap));
		if (w_ht40_check() != 0) {              /* lavender (mk_wlanht40.py): + 40 MHz, short GI 40, DSSS/CCK in 40 */
			p[2] = 0x6E;
			p[3] = 0x10;
		}
		p += sizeof(htcap);
''')
open(path, 'w', newline='').write(s)

path = f'{tree}/bsd/dev/redwood_apple80211.c'
s = open(path, newline='').read()
sub('''extern int lv_wlan_joined_ht;                   /* (TopazModem.cpp, mk_wlancc.py) */
''', '''extern int lv_wlan_joined_ht;                   /* (TopazModem.cpp, mk_wlancc.py) */
extern int lv_wlan_joined_40;                   /* 40 MHz, the other half above (1) / below (-1) (mk_wlanht40.py) */
''')
sub('''			channel_fill(&answer.channel, state->bss.frequency, 0);
			error = give(request, &answer, sizeof(answer));
''', '''			channel_fill(&answer.channel, state->bss.frequency, 0);
			if (lv_wlan_joined_40 != 0) {       /* lavender (mk_wlanht40.py): 40 MHZ (0x4), the other half above (0x200) */
				answer.channel.flags = (answer.channel.flags & ~CHANNEL_20MHZ) | 0x4u | (lv_wlan_joined_40 > 0 ? 0x200u : 0);
			}
			error = give(request, &answer, sizeof(answer));
''')
sub('''		int32_t rate = 72;
		(void)PE_parse_boot_argn("lv_wlan_rate", &rate, sizeof(rate));
		if (state->phase != REDWOOD_STA_JOINED) {
''', '''		int32_t rate = lv_wlan_joined_40 != 0 ? 150 : 72;   /* (mk_wlanht40.py: HT40 MCS7) */
		(void)PE_parse_boot_argn("lv_wlan_rate", &rate, sizeof(rate));
		if (state->phase != REDWOOD_STA_JOINED) {
''')
sub('''	(void)PE_parse_boot_argn("lv_wlan_rate", &rate, sizeof(rate));
	rssi = state->bss.rssi;
''', '''	rate = lv_wlan_joined_40 != 0 ? 150 : 72;   /* (mk_wlanht40.py) */
	(void)PE_parse_boot_argn("lv_wlan_rate", &rate, sizeof(rate));
	rssi = state->bss.rssi;
''')
open(path, 'w', newline='').write(s)
print('mk_wlanht40: 40 MHz when the access point runs it (lv_wlan_bw=20: never)')
