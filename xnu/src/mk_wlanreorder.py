"""lavender: Wi-Fi receive reordering on the host (patch 1298).

Measured with xnu 1297 (run wf2, fast.com 5.5 Mbit/s): TCP counted 100-500 out-of-order segments a second while
the radio received about 1 MB/s. The WCN firmware hands A-MPDU subframes over in the HTT in-order indications in
the order they were decoded; on Linux ath10k reports the block-ack session to mac80211
(ieee80211_start_rx_ba_session_offl) and mac80211 puts the frames back in sequence order on the host. Here
nothing did, every hole looked like a loss to the sender (duplicate ACKs, fast retransmit, congestion window
halved).

Now, before w_rx_native(): unicast QoS data frames are put in 802.11 sequence order per TID (window 64, as an HT
block-ack session), using the original 802.11 header the firmware leaves in the rx descriptor (hdr_status: frame
control, QoS control, sequence control). A frame behind the window start is handed on as it is (TCP copes with a
late one); a hole is given up after lv_wlan_reorder_ms (default 100, as mac80211's reorder timeout). Boot-arg
lv_wlan_reorder (default 1; 0 = as before). The LVW line gets "| reorder held N late N gaps N".

usage: python mk_wlanreorder.py XNU_TREE   (after mk_wlanstat.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


T = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
patch(T, '''static void
htt_rx(const uint8_t *p, uint32_t len)
{''', '''/*
 * lavender (mk_wlanreorder.py): receive reordering per TID, as mac80211 does for ath10k (window 64). d = the start
 * of an rx buffer (descriptor + payload); the original 802.11 header is in hdr_status.
 */
#define RXR_WIN         64
#define RXR_TIDS        8
#define RXR_FRAME       1700
struct rxr_slot { uint32_t ms; uint16_t len; uint16_t seq; bool used; uint8_t f[RXR_FRAME]; };
struct rxr_tid { bool on; uint16_t head; uint32_t held; struct rxr_slot *s; };
static struct rxr_tid rxr[RXR_TIDS];
static int rxr_mode = -1;
static uint32_t rxr_ms = 100, rxr_held, rxr_late, rxr_gaps, rxr_seen, rxr_ahead, rxr_said;

static void
rxr_release(struct rxr_tid *t)
{
	/* hand on what lies in order from the head */
	while (t->held != 0) {
		struct rxr_slot *x = &t->s[t->head % RXR_WIN];
		if (!x->used || x->seq != t->head) {
			break;
		}
		x->used = false;
		t->held--;
		w_rx_native(x->f, x->len);
		t->head = (t->head + 1) & 0xfff;
	}
}

static void
rxr_skip_to(struct rxr_tid *t, uint16_t to)
{
	/* give up on the holes before 'to', handing on what was held there */
	while (t->head != to) {
		struct rxr_slot *x = &t->s[t->head % RXR_WIN];
		if (x->used && x->seq == t->head) {
			x->used = false;
			t->held--;
			w_rx_native(x->f, x->len);
		} else {
			rxr_gaps++;
		}
		t->head = (t->head + 1) & 0xfff;
	}
	rxr_release(t);
}

static void
rxr_input(const uint8_t *d, const uint8_t *f, uint32_t len)
{
	if (rxr_mode < 0) {
		rxr_mode = 1;
		(void)PE_parse_boot_argn("lv_wlan_reorder", &rxr_mode, sizeof(rxr_mode));
		(void)PE_parse_boot_argn("lv_wlan_reorder_ms", &rxr_ms, sizeof(rxr_ms));
	}
	const uint8_t *h = d + 4 * OFF_HDR_STATUS;      /* the frame's own 802.11 header */
	uint32_t hl = ((h[1] & 3) == 3) ? 30 : 24;
	if (rxr_said < 3 && len >= 24) {
		rxr_said++;                             /* what the two headers look like (diagnostics) */
		LOG("rxr: hdr_status %02x%02x seq %02x%02x qos %02x | frame %02x%02x seq %02x%02x len %u", h[0], h[1], h[22], h[23],
		    h[24], f[0], f[1], f[22], f[23], len);
	}
	if (rxr_mode == 0 || (h[0] & 0x8C) != 0x88 || (h[4] & 1) != 0 || len > RXR_FRAME) {
		w_rx_native(f, len);                    /* not unicast QoS data */
		return;
	}
	uint8_t tid = h[hl] & 7;
	rxr_seen++;
	uint16_t seq = (uint16_t)(((uint32_t)h[22] | ((uint32_t)h[23] << 8)) >> 4);
	struct rxr_tid *t = &rxr[tid];
	if (t->s == NULL) {
		t->s = (struct rxr_slot *)IOMallocData(sizeof(struct rxr_slot) * RXR_WIN);
		if (t->s == NULL) {
			w_rx_native(f, len);
			return;
		}
		bzero(t->s, sizeof(struct rxr_slot) * RXR_WIN);
	}
	if (!t->on) {
		t->on = true;
		t->head = seq;
	}
	uint16_t dist = (uint16_t)((seq - t->head) & 0xfff);
	if (dist >= 2048) {
		rxr_late++;                             /* behind the window: late, or an A-MSDU's next part */
		if (((t->head - seq) & 0xfff) > 256) {
			/* far behind: a new session (another join); start again from here */
			rxr_skip_to(t, (uint16_t)((t->head + RXR_WIN) & 0xfff));
			t->head = (uint16_t)((seq + 1) & 0xfff);
		}
		w_rx_native(f, len);
		return;
	}
	rxr_ahead += dist != 0;
	if (dist >= RXR_WIN) {
		rxr_skip_to(t, (uint16_t)((seq - RXR_WIN + 1) & 0xfff));
		dist = (uint16_t)((seq - t->head) & 0xfff);
	}
	if (dist == 0 && t->held == 0) {
		w_rx_native(f, len);
		t->head = (t->head + 1) & 0xfff;
		return;
	}
	struct rxr_slot *x = &t->s[seq % RXR_WIN];
	if (x->used && x->seq == seq) {
		w_rx_native(f, len);                    /* another part of an A-MSDU that is held: on at once */
		return;
	}
	x->used = true;
	x->seq = seq;
	x->len = (uint16_t)len;
	x->ms = g_ms;
	memcpy(x->f, f, len);
	t->held++;
	rxr_held++;
	rxr_release(t);
}

/* from the watch loop: holes older than lv_wlan_reorder_ms are given up */
static void
rxr_poll(void)
{
	for (uint32_t i = 0; i < RXR_TIDS; i++) {
		struct rxr_tid *t = &rxr[i];
		if (t->held == 0) {
			continue;
		}
		uint32_t oldest = ~0u;
		uint16_t first = t->head;
		for (uint32_t k = 1; k < RXR_WIN; k++) {
			struct rxr_slot *x = &t->s[(t->head + k) % RXR_WIN];
			if (x->used && x->seq == ((t->head + k) & 0xfff)) {
				if (oldest == ~0u) {
					first = x->seq;
				}
				oldest = MIN(oldest, x->ms);
			}
		}
		if (oldest != ~0u && g_ms - oldest >= rxr_ms) {
			rxr_skip_to(t, first);
		}
	}
}

static void
htt_rx(const uint8_t *p, uint32_t len)
{''')
patch(T, '''				w_rx_native(htt_buf + (pa - htt_buf_pa) + 4 * OFF_MSDU_PAYLOAD, mlen);''',
      '''				rxr_input(htt_buf + (pa - htt_buf_pa), htt_buf + (pa - htt_buf_pa) + 4 * OFF_MSDU_PAYLOAD, mlen);''')
patch(T, '''	(void)ms;
	lv_wlan_stat_tick();
''', '''	(void)ms;
	lv_wlan_stat_tick();
	rxr_poll();                                 /* (mk_wlanreorder.py) */
''')
patch(T, '''	LOG("LVW t=%u rx %u (%u bytes) tx %u done %u fail %u drop %u | rx bad %u big %u | busy %u etxq %u cefull %u step %u ms",
	    g_ms, rx_up - l_rx, rx_up_bytes - l_rxb, tx_sent - l_tx, tx_done - l_done, tx_fail - l_fail, tx_drop - l_drop,
	    rx_bad - l_bad, rx_big - l_big, busy, etxq_tail - etxq_head, cefull, lv_wlan_step);''',
      '''	static uint32_t l_held, l_late, l_gaps, l_seen, l_ahead;
	LOG("LVW t=%u rx %u (%u bytes) tx %u done %u fail %u drop %u | rx bad %u big %u | busy %u etxq %u cefull %u step %u ms"
	    " | reorder seen %u ahead %u held %u late %u gaps %u",
	    g_ms, rx_up - l_rx, rx_up_bytes - l_rxb, tx_sent - l_tx, tx_done - l_done, tx_fail - l_fail, tx_drop - l_drop,
	    rx_bad - l_bad, rx_big - l_big, busy, etxq_tail - etxq_head, cefull, lv_wlan_step,
	    rxr_seen - l_seen, rxr_ahead - l_ahead, rxr_held - l_held, rxr_late - l_late, rxr_gaps - l_gaps);
	l_seen = rxr_seen;
	l_ahead = rxr_ahead;
	l_held = rxr_held;
	l_late = rxr_late;
	l_gaps = rxr_gaps;''')
print('ok')
