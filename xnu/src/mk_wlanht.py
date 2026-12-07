"""lavender: Wi-Fi joins as HT20 with WMM (patch 1300).

Measured with xnu 1297/1298 (runs wf2-wf4): fast.com 5.5-7.5 Mbit/s, and every received data frame carried frame
control 0x0802/0x0842 in the rx descriptor's original header - plain (non-QoS) data, so the link was legacy
802.11g at 54 Mbit/s at best, without A-MPDU. The cause was ours: the association request had no HT Capabilities
and no WMM element, and WMI peer assoc said phy mode 11g with zero HT caps and no HT rates. On Linux the same
firmware gets them from mac80211 (ath10k_peer_assoc_h_ht / _h_qos, chan_to_phymode).

Now, when the AP's beacon has HT Capabilities (and WMM for QoS):
- the association request carries HT Capabilities (20 MHz, short GI 20, SM power save off, A-MPDU 64 KB / 8 us,
  MCS 0-7) and the WMM information element;
- vdev start and peer assoc say 11ng/11na HT20; peer assoc gets the QOS and HT flags, the AP's HT caps, A-MPDU
  size and density, the HT rate flag (+ short GI) and the MCS the AP receives (0-7, one stream);
- data frames go to the firmware with TID 0 instead of "non-QoS" (the firmware adds the QoS header and aggregates
  them, as ath10k does with skb priority 0); EAPOL in the clear stays non-QoS;
- w_rx_native skips a QoS control field if the firmware leaves one in the native wifi header.
Boot-arg lv_wlan_ht (default 1; 0 = legacy 11g as before). The join line logs "ht N wmm N".

usage: python mk_wlanht.py XNU_TREE   (after mk_wlanreorder.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


T = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'

# HT/WMM state, decided from the chosen AP's beacon (s_body)
patch(T, '''static uint8_t *
w_channel(uint8_t *p, uint32_t freq)
{''', '''static bool w_ht_check(void);                /* lavender (mk_wlanht.py) */
static bool s_ht, s_wmm;

static uint8_t *
w_channel(uint8_t *p, uint32_t freq)
{''')
patch(T, '''	c = w_p32(c, freq < 4000 ? 1 : 0);
	c = w_p32(c, (40u << 8) | (40u << 16));''', '''	c = w_p32(c, w_ht_check() ? (freq < 4000 ? 5 : 4) : (freq < 4000 ? 1 : 0));   /* 11ng/11na HT20 : 11g/11a */
	c = w_p32(c, (40u << 8) | (40u << 16));''')
patch(T, '''		if (ies[o] == id) {
			return ies + o;
		}
	}
	return NULL;
}
''', '''		if (ies[o] == id) {
			return ies + o;
		}
	}
	return NULL;
}

/* lavender (mk_wlanht.py): HT20 when the AP has HT Capabilities; WMM (QoS) when it has the WMM element */
static bool
w_ht_check(void)
{
	static int mode = -1;
	if (mode < 0) {
		mode = 1;
		(void)PE_parse_boot_argn("lv_wlan_ht", &mode, sizeof(mode));
	}
	s_wmm = false;
	for (uint32_t o = 0; o + 2 <= s_body_len && o + 2 + s_body[o + 1] <= s_body_len; o += 2 + s_body[o + 1]) {
		const uint8_t *ie = s_body + o;
		if (ie[0] == 221 && ie[1] >= 7 && ie[2] == 0x00 && ie[3] == 0x50 && ie[4] == 0xF2 && ie[5] == 2) {
			s_wmm = mode != 0;
		}
	}
	const uint8_t *ht = w_find_ie(s_body, s_body_len, 45);
	s_ht = mode != 0 && s_wmm && ht != NULL && ht[1] >= 26;
	return s_ht;
}
''')

# association request: HT Capabilities + WMM information element
patch(T, '''	if (s_rsn) {
		memcpy(p, s_rsn_ie, sizeof(s_rsn_ie));
		p += sizeof(s_rsn_ie);
	}
	s_assoc_req_len = (uint32_t)(p - f);''', '''	if (s_rsn) {
		memcpy(p, s_rsn_ie, sizeof(s_rsn_ie));
		p += sizeof(s_rsn_ie);
	}
	if (w_ht_check()) {                         /* lavender (mk_wlanht.py) */
		static const uint8_t htcap[28] = {
			45, 26,
			0x2C, 0x00,                         /* 20 MHz, SM power save off, short GI 20 */
			0x1B,                               /* A-MPDU 64 KB, spacing 8 us */
			0xFF, 0, 0, 0, 0, 0, 0, 0, 0, 0,    /* MCS 0-7 */
			0, 0,                               /* highest rate: from the MCS */
			0x01, 0, 0, 0,                      /* tx MCS set = rx */
			0, 0,                               /* HT extended caps */
			0, 0, 0, 0,                         /* beamforming */
			0                                   /* antenna selection */
		};
		memcpy(p, htcap, sizeof(htcap));
		p += sizeof(htcap);
	}
	if (s_wmm) {
		static const uint8_t wmm[9] = { 221, 7, 0x00, 0x50, 0xF2, 2, 0, 1, 0 };   /* WMM information, no U-APSD */
		memcpy(p, wmm, sizeof(wmm));
		p += sizeof(wmm);
	}
	s_assoc_req_len = (uint32_t)(p - f);''')

# peer assoc: QoS/HT flags, HT caps, A-MPDU, phy mode, HT rates
patch(T, '''	uint8_t m[4 + 76 + 4 + 16 + 4 + 4 + 16] = {}, *p, *r, rates[16];
	uint32_t n = w_ap_rates(rates), rl = (MIN(n, 16u) + 3) & ~3u;''', '''	uint8_t m[4 + 76 + 4 + 16 + 4 + 8 + 4 + 16] = {}, *p, *r, rates[16], mcs[8];
	uint32_t n = w_ap_rates(rates), rl = (MIN(n, 16u) + 3) & ~3u;
	uint32_t flags = 0, htcaps = 0, maxmpdu = 0, density = 0, rcaps = 0, nmcs = 0;
	const uint8_t *ht = w_ht_check() ? w_find_ie(s_body, s_body_len, 45) : NULL;   /* lavender (mk_wlanht.py) */
	if (s_wmm) {
		flags |= 0x2;                           /* WMI_TLV_PEER_QOS */
	}
	if (ht != NULL) {
		static const uint8_t dens[8] = { 0, 1, 1, 1, 1, 2, 4, 8 };
		uint32_t apcap = (uint32_t)(ht[2] | ht[3] << 8);
		flags |= 0x1000;                        /* WMI_TLV_PEER_HT */
		htcaps = apcap & 0x002C;
		maxmpdu = (1u << (13 + (ht[4] & 3))) - 1;
		density = dens[(ht[4] >> 2) & 7];
		rcaps = 0x08 | ((apcap & 0x0020) ? 0x04 : 0);   /* WMI_RC_HT_FLAG | WMI_RC_SGI_FLAG */
		for (uint32_t i = 0; i < 8; i++) {
			if (ht[5] & (1u << i)) {
				mcs[nmcs++] = (uint8_t)i;
			}
		}
	}
	uint32_t hl = (nmcs + 3) & ~3u;''')
patch(T, '''	p = w_p32(p, PEER_FLAG_AUTH | (s_rsn ? PEER_FLAG_NEED_PTK_4WAY : 0));
	p = w_p32(p, caps);
	p = w_p32(p, 1);                            /* listen interval */
	p += 4 * 6;                                 /* ht caps, max mpdu, density, rate caps; nss below */
	p -= 4 * 2;
	p = w_p32(p, 1);                            /* nss */
	p = w_p32(p, 0);                            /* vht caps */
	p = w_p32(p, s_freq < 4000 ? 1 : 0);        /* phy mode: 11g / 11a */
	p += 8;
	p = w_p32(p, MIN(n, 16u));
	p = w_p32(p, 0);''', '''	p = w_p32(p, PEER_FLAG_AUTH | (s_rsn ? PEER_FLAG_NEED_PTK_4WAY : 0) | flags);
	p = w_p32(p, caps);
	p = w_p32(p, 1);                            /* listen interval */
	p = w_p32(p, htcaps);
	p = w_p32(p, maxmpdu);
	p = w_p32(p, density);
	p = w_p32(p, rcaps);
	p = w_p32(p, 1);                            /* nss */
	p = w_p32(p, 0);                            /* vht caps */
	p = w_p32(p, ht != NULL ? (s_freq < 4000 ? 5 : 4) : (s_freq < 4000 ? 1 : 0));   /* 11ng/11na HT20 : 11g/11a */
	p += 8;
	p = w_p32(p, MIN(n, 16u));
	p = w_p32(p, nmcs);''')
patch(T, '''	p = r + rl;
	p = wmi_put_tlv(p, TAG_ARRAY_BYTE, 0);
	wmi_put_tlv(p, TAG_VHT_RATE_SET, 16);
	return wmi_send(CMD_PEER_ASSOC, m, 4 + 76 + 4 + rl + 4 + 4 + 16);''', '''	p = r + rl;
	r = wmi_put_tlv(p, TAG_ARRAY_BYTE, hl);
	memcpy(r, mcs, nmcs);
	p = r + hl;
	wmi_put_tlv(p, TAG_VHT_RATE_SET, 16);
	LOG("t=%u ms: join: ht %u wmm %u mcs %u caps 0x%x ampdu %u/%u us", g_ms, ht != NULL, s_wmm, nmcs, htcaps, maxmpdu,
	    density);
	return wmi_send(CMD_PEER_ASSOC, m, 4 + 76 + 4 + rl + 4 + hl + 4 + 16);''')

# data frames with TID 0 to a QoS AP
patch(T, '''	p = put16(p, (uint16_t)(TXF1_TID_NONQOS | TXF1_POSTPONED));   /* vdev 0 */''',
      '''	p = put16(p, (uint16_t)((s_wmm && !clear ? 0u : TXF1_TID_NONQOS) | TXF1_POSTPONED));   /* vdev 0; TID 0 (mk_wlanht.py) */''')

# QoS control in a native wifi header, if any
patch(T, '''	uint32_t hl = ((f[1] & 3) == 3) ? 30 : 24;
	const uint8_t *da = f + 4, *sa = (f[1] & 2) ? f + 16 : f + 10;   /* from DS: addr3 is the source */''',
      '''	uint32_t hl = (((f[1] & 3) == 3) ? 30 : 24) + ((f[0] & 0x80) ? 2 : 0);   /* + QoS control (mk_wlanht.py) */
	const uint8_t *da = f + 4, *sa = (f[1] & 2) ? f + 16 : f + 10;   /* from DS: addr3 is the source */''')
print('ok')
