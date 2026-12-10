r"""lavender: the join log says what channel width the access point runs (patch 1360).

The station joins in HT20 on one radio chain (mk_wlanht.py): 72 Mbit/s on the air, ~40 Mbit/s in a speed test
(the user's remark of 2026-12-10: 38 Mbit/s, another device on the same router twice that). Whether a wider
channel is to be had depends on the access point - its HT Capabilities say whether it can do 40 MHz, its HT
Operation element whether it does (a secondary channel above or below and "any width" for its stations) - and on
the firmware's own HT / VHT capabilities in SERVICE_READY. Neither was in the log.

Now: "wmi: fw ... rf_chains N ht_cap 0x.. vht_cap 0x.." and, at every join, "join: the AP: ht cap 0x....,
operation: primary N, secondary N, any width N, vht N".

usage: python mk_wlanwidthlog.py XNU_TREE   (after mk_metaldefault.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''			uint32_t fw, a0, rf;
			memcpy(&fw, v, 4);
			memcpy(&a0, v + 4, 4);
			memcpy(&rf, v + 4 + 24 + 8, 4);
			LOG("wmi: fw %08x abi %08x rf_chains %u", fw, a0, rf);
''', '''			uint32_t fw, a0, rf, hc = 0, vc = 0;
			memcpy(&fw, v, 4);
			memcpy(&a0, v + 4, 4);
			memcpy(&rf, v + 4 + 24 + 8, 4);
			if (l >= 48) {                          /* lavender (mk_wlanwidthlog.py): ht_cap_info, vht_cap_info */
				memcpy(&hc, v + 40, 4);
				memcpy(&vc, v + 44, 4);
			}
			LOG("wmi: fw %08x abi %08x rf_chains %u ht_cap 0x%x vht_cap 0x%x", fw, a0, rf, hc, vc);
''')

sub('''	lv_wlan_joined_ht = ht != NULL;
	return wmi_send(CMD_PEER_ASSOC, m, 4 + 76 + 4 + rl + 4 + hl + 4 + 16);
''', '''	lv_wlan_joined_ht = ht != NULL;
	{
		/* lavender (mk_wlanwidthlog.py): what width the access point can do (HT Capabilities bit 1) and does
		 * (HT Operation: a secondary channel 1 above / 3 below, and any width for its stations) */
		const uint8_t *ac = w_find_ie(s_body, s_body_len, 45), *op = w_find_ie(s_body, s_body_len, 61);
		LOG("join: the AP: ht cap 0x%04x, operation: primary %u, secondary %u, any width %u, vht %u",
		    ac != NULL && ac[1] >= 2 ? (unsigned)(ac[2] | ac[3] << 8) : 0u, op != NULL && op[1] >= 2 ? op[2] : 0u,
		    op != NULL && op[1] >= 2 ? op[3] & 3u : 0u, op != NULL && op[1] >= 2 ? (op[3] >> 2) & 1u : 0u,
		    w_find_ie(s_body, s_body_len, 191) != NULL);
	}
	return wmi_send(CMD_PEER_ASSOC, m, 4 + 76 + 4 + rl + 4 + hl + 4 + 16);
''')

open(path, 'w', newline='').write(s)
print("mk_wlanwidthlog: the join log names the access point's channel width")
