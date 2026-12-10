r"""lavender: the station says it can receive STBC; the A-MPDU spacing table (patch 1363).

1. The receive statistics (mk_wlanrxstat.py) show the access point settling two steps under its top rate towards
   us (MCS 4-5 of 7) at -48 dBm. The firmware can receive space-time block coding over one stream (SERVICE_READY
   ht_cap_info bits 4-5, 0x381b here) and the user's access point can send it (HT Capabilities bit 7, 0x11ee), but
   our HT Capabilities in the association request did not say so, so every transmission came from one antenna's
   worth of diversity. Android's driver for this chip advertises it (gEnableRXSTBC=1).
   Now: Rx STBC 1 stream (HT Capabilities bits 8-9) in the association request when the firmware has it, and for
   an access point that can send STBC the peer carries WMI_TLV_PEER_STBC and WMI_RC_TX_STBC_FLAG, as ath10k
   (ath10k_peer_assoc_h_ht). Boot-arg lv_wlan_stbc=0: as before.
2. PEER_ASSOC's minimum MPDU start spacing came from a table one step short for the upper half of the codes
   (2 / 4 / 8 / 16 us were sent as 1 / 2 / 4 / 8): our A-MPDUs could be packed tighter than the access point asked
   for. The table is ath10k_parse_mpdudensity()'s now.

usage: python mk_wlanstbc.py XNU_TREE   (after mk_wlanrxstat.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''static bool wmi_init_sent, wmi_ready, wmi_seen_bmap, wmi_seen_reqs;
''', '''static bool wmi_init_sent, wmi_ready, wmi_seen_bmap, wmi_seen_reqs;
static uint32_t wmi_ht_cap_info;            /* lavender (mk_wlanstbc.py): SERVICE_READY's (bits 4-5: Rx STBC streams) */
''')
sub('''			LOG("wmi: fw %08x abi %08x rf_chains %u ht_cap 0x%x vht_cap 0x%x", fw, a0, rf, hc, vc);
''', '''			LOG("wmi: fw %08x abi %08x rf_chains %u ht_cap 0x%x vht_cap 0x%x", fw, a0, rf, hc, vc);
			wmi_ht_cap_info = hc;
''')

sub('''/* lavender (mk_wlanht40.py): 40 MHz when the access point runs it''', '''/* lavender (mk_wlanstbc.py): we say we receive STBC (one stream) when the firmware can; lv_wlan_stbc=0: no */
static bool
w_rx_stbc(void)
{
	static int on = -1;
	if (on < 0) {
		on = 1;
		(void)PE_parse_boot_argn("lv_wlan_stbc", &on, sizeof(on));
	}
	return on != 0 && (wmi_ht_cap_info & 0x30) != 0 && w_ht_check();
}

/* lavender (mk_wlanht40.py): 40 MHz when the access point runs it''')

sub('''		static const uint8_t dens[8] = { 0, 1, 1, 1, 1, 2, 4, 8 };
''', '''		static const uint8_t dens[8] = { 0, 1, 1, 1, 2, 4, 8, 16 };   /* us (mk_wlanstbc.py: ath10k_parse_mpdudensity) */
''')
sub('''		if (sec != 0) {
			flags |= 0x2000;                    /* WMI_TLV_PEER_40MHZ */
		}
''', '''		if (sec != 0) {
			flags |= 0x2000;                    /* WMI_TLV_PEER_40MHZ */
		}
		if (w_rx_stbc() && (apcap & 0x0080)) {  /* lavender (mk_wlanstbc.py): the access point can send STBC */
			flags |= 0x8000;                    /* WMI_TLV_PEER_STBC */
			htcaps |= 0x0080;
		}
''')
sub('''		                                        /* WMI_RC_HT_FLAG | WMI_RC_SGI_FLAG (at that width) | WMI_RC_CW40_FLAG */
''', '''		                                        /* WMI_RC_HT_FLAG | WMI_RC_SGI_FLAG (at that width) | WMI_RC_CW40_FLAG */
		if (flags & 0x8000) {
			rcaps |= 0x20;                      /* WMI_RC_TX_STBC_FLAG (mk_wlanstbc.py) */
		}
''')
sub('''		if (w_ht40_check() != 0) {              /* lavender (mk_wlanht40.py): + 40 MHz, short GI 40, DSSS/CCK in 40 */
			p[2] = 0x6E;
			p[3] = 0x10;
		}
''', '''		if (w_ht40_check() != 0) {              /* lavender (mk_wlanht40.py): + 40 MHz, short GI 40, DSSS/CCK in 40 */
			p[2] = 0x6E;
			p[3] = 0x10;
		}
		if (w_rx_stbc()) {                      /* lavender (mk_wlanstbc.py): Rx STBC, one stream */
			p[3] |= 0x01;
		}
''')
open(path, 'w', newline='').write(s)
print('mk_wlanstbc: Rx STBC advertised (lv_wlan_stbc=0: no), the A-MPDU spacing table')
