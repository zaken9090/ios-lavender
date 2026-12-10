r"""lavender: how the access point sends to us - rate, width, aggregation (patch 1362, diagnostics).

With the 40 MHz channel (mk_wlanht40.py) a speed test gave 35 Mbit/s against 23 on 20 MHz in the same minutes
(runs wb1210e / wb1210d): better, but 150 Mbit/s on the air should give ~90. 33 and 43 Mbit/s are what 72 and
150 Mbit/s give when every frame goes alone, without A-MPDU aggregation - so the log has to say how frames arrive.

1. HTT RX_ADDBA / RX_DELBA (the firmware accepted / dropped a block-ack agreement the access point asked for) and
   WMI TX_ADDBA_COMPLETE / TX_DELBA_COMPLETE (ours, for what we send) are logged, and the first message of every
   other HTT kind once.
2. lv_wlan_stat=1: a second line a second while frames arrive, from the receive descriptors' PPDU start (valid in
   the first frame of each transmission; HT-SIG: MCS, width, short GI, STBC, the aggregation bit):
     LVR ppdu N (ht N: 40 MHz N, short GI N, stbc N, aggregated N; legacy N, other N) msdu N | mcs0..7 N N N N N N N N
         | tx completions in N messages
   (default 0, as the LVW line).

Measured (runs wb1210f 40 MHz / wb1210g lv_wlan_bw=20, the user's router at -48 dBm, 24 networks on the band):
every transmission to us is an A-MPDU of ~20 frames; on 40 MHz mostly MCS 4 (81 Mbit/s), on 20 MHz MCS 5
(52 Mbit/s), no short GI, MCS 7 only probed - 35 and 29 Mbit/s in the speed test. The access point's rate control
settles two steps under the top rate; aggregation was never the limit. What we send completes 6-11 frames a
message (aggregated too).

Tried with these counters and removed (LEFTOVERS): Rx STBC in our HT Capabilities (the firmware can, the router can
send it) - the router then sent every transmission with STBC, at the same MCS (4.06 against 4.25 on average, 31
against 34 Mbit/s; runs wb1210j / k).

usage: python mk_wlanrxstat.py XNU_TREE   (after mk_wlanht40.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''static void
htt_rx(const uint8_t *p, uint32_t len)
{
	uint8_t type = len != 0 ? p[0] : 0xFF;
	htt_msgs++;
''', '''/* lavender (mk_wlanrxstat.py): how the access point's transmissions arrive (the LVR line, lv_wlan_stat=1) */
static uint32_t rs_ppdu, rs_ht, rs_40, rs_sgi, rs_stbc, rs_agg, rs_leg, rs_other, rs_msdu, rs_mcs[8], rs_txc;

static void
htt_rx(const uint8_t *p, uint32_t len)
{
	uint8_t type = len != 0 ? p[0] : 0xFF;
	htt_msgs++;
	{
		/* lavender (mk_wlanrxstat.py) */
		static uint32_t seen = (1u << T2H_VERSION_CONF) | (1u << 0x07) | (1u << T2H_RX_IN_ORD_PADDR_IND);
		if ((type == 0x05 || type == 0x06) && len >= 4) {     /* RX_ADDBA / RX_DELBA: window, tid | peer << 4 */
			uint16_t info;
			memcpy(&info, p + 2, 2);
			LOG("t=%u ms: htt: %s tid %u peer %u window %u", g_ms, type == 0x05 ? "RX_ADDBA" : "RX_DELBA", info & 0xFu,
			    info >> 4, p[1]);
		} else if (type < 32 && !(seen & (1u << type))) {
			seen |= 1u << type;
			LOG("t=%u ms: htt: the first message of kind 0x%x (%u bytes)", g_ms, type, len);
		}
	}
''')

sub('''			htt_msdus++;
			uint16_t mlen;
''', '''			htt_msdus++;
			{
				/* lavender (mk_wlanrxstat.py): the first frame of a transmission carries its PPDU start -
				 * info1 >> 24: the preamble (4 legacy, 8 / 9 HT), info2: HT-SIG1 (MCS, bit 7 40 MHz),
				 * info3: HT-SIG2 (bit 3 aggregation, bits 4-5 STBC, bit 7 short GI) */
				const uint8_t *desc = htt_buf + (pa - htt_buf_pa);
				uint32_t att, i1, i2, i3;
				memcpy(&att, desc + 4 * OFF_ATTENTION, 4);
				rs_msdu++;
				if (att & 1) {
					memcpy(&i1, desc + 4 * (OFF_PPDU_START + 5), 4);
					memcpy(&i2, desc + 4 * (OFF_PPDU_START + 6), 4);
					memcpy(&i3, desc + 4 * (OFF_PPDU_START + 7), 4);
					rs_ppdu++;
					if ((i1 >> 24) == 8 || (i1 >> 24) == 9) {
						rs_ht++;
						rs_mcs[i2 & 7]++;
						rs_40 += (i2 >> 7) & 1;
						rs_sgi += (i3 >> 7) & 1;
						rs_stbc += ((i3 >> 4) & 3) != 0;
						rs_agg += (i3 >> 3) & 1;
					} else if ((i1 >> 24) == 4) {
						rs_leg++;
					} else {
						rs_other++;
					}
				}
			}
			uint16_t mlen;
''')

sub('''	LOG("LVW t=%u rx %u (%u bytes) tx %u done %u fail %u drop %u | rx bad %u big %u | busy %u etxq %u cefull %u step %u ms",
	    g_ms, rx_up - l_rx, rx_up_bytes - l_rxb, tx_sent - l_tx, tx_done - l_done, tx_fail - l_fail, tx_drop - l_drop,
	    rx_bad - l_bad, rx_big - l_big, busy, etxq_tail - etxq_head, cefull, lv_wlan_step);
''', '''	LOG("LVW t=%u rx %u (%u bytes) tx %u done %u fail %u drop %u | rx bad %u big %u | busy %u etxq %u cefull %u step %u ms",
	    g_ms, rx_up - l_rx, rx_up_bytes - l_rxb, tx_sent - l_tx, tx_done - l_done, tx_fail - l_fail, tx_drop - l_drop,
	    rx_bad - l_bad, rx_big - l_big, busy, etxq_tail - etxq_head, cefull, lv_wlan_step);
	if (rs_msdu != 0) {
		/* lavender (mk_wlanrxstat.py) */
		LOG("LVR ppdu %u (ht %u: 40 MHz %u, short GI %u, stbc %u, aggregated %u; legacy %u, other %u) msdu %u | mcs0..7 %u %u %u %u %u %u %u %u | tx completions in %u messages",
		    rs_ppdu, rs_ht, rs_40, rs_sgi, rs_stbc, rs_agg, rs_leg, rs_other, rs_msdu, rs_mcs[0], rs_mcs[1], rs_mcs[2],
		    rs_mcs[3], rs_mcs[4], rs_mcs[5], rs_mcs[6], rs_mcs[7], rs_txc);
		rs_ppdu = rs_ht = rs_40 = rs_sgi = rs_stbc = rs_agg = rs_leg = rs_other = rs_msdu = rs_txc = 0;
		bzero(rs_mcs, sizeof(rs_mcs));
	}
''')

sub('''	uint32_t n = p[2], st = p[1] & 7;
	for (uint32_t i = 0; i < n && 4 + 2 * (i + 1) <= len; i++) {
''', '''	uint32_t n = p[2], st = p[1] & 7;
	rs_txc++;                                   /* lavender (mk_wlanrxstat.py) */
	for (uint32_t i = 0; i < n && 4 + 2 * (i + 1) <= len; i++) {
''')

sub('''	switch (id) {
	case WMI_EV_SERVICE_AVAILABLE: {
''', '''	if ((id == 0x8001 || id == 0x8002) && len >= 28) {
		/* lavender (mk_wlanrxstat.py): TX_DELBA_COMPLETE / TX_ADDBA_COMPLETE {vdev, peer address (8), tid, status} */
		uint32_t tid, st;
		memcpy(&tid, d + 20, 4);
		memcpy(&st, d + 24, 4);
		LOG("t=%u ms: wmi: %s tid %u status %u", g_ms, id == 0x8002 ? "TX_ADDBA_COMPLETE" : "TX_DELBA_COMPLETE", tid, st);
	}
	switch (id) {
	case WMI_EV_SERVICE_AVAILABLE: {
''')

open(path, 'w', newline='').write(s)
print('mk_wlanrxstat: RX_ADDBA / RX_DELBA in the log, the LVR line with lv_wlan_stat=1')
