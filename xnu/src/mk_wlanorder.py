r"""lavender: the Wi-Fi receive ring as large as ath10k's, and what arrives counted by sequence number (patch 1364).

The user's report (2026-12-10): speedtest.net 50+ Mbit/s, fast.com 2 Mbit/s, YouTube Shorts slow. The two slow
ones ran while the thermal model held the CPU at its floor (mk_vadc.py: the calibration channel), so they say
little about the radio. What is left for this patch, from the log of that session (lv_wlan_stat=1, the LVN line):
55 % of the TCP segments of the speed test and 29 % of fast.com's arrived "out of order" - after a segment was
missing. A nearby server lives with that; a far one (long round trip) does not.

Our own path keeps the order (one thread: ce_poll -> htt_rx -> w_rx_native -> ifnet_input; nothing dropped on the
way, "dropped in" 0), and the firmware reorders what the block-ack window holds itself (HTT RX_IN_ORD_PADDR_IND, no
RX_ADDBA for the host). So frames are missing before they reach us. The suspect: the receive ring. The firmware
takes every frame's buffer from it - also the ones it keeps while a retransmission is awaited - and what finds no
buffer is dropped after the air has acknowledged it. We gave it 255 buffers; ath10k gives the WCN3990 1023 in a
ring of 2048 (HTT_RX_RING_FILL_LEVEL).

1. lv_wlan_rxbufs=N: buffers in the receive ring (63..2047; default 1023, as ath10k; 255 = before this patch).
   The ring is the next power of two; if the modem pool is short of the 2 MB, the old 255.
2. lv_wlan_stat=1 gets a third line a second, from the receive descriptor of every unicast data frame (sequence
   number, traffic class and retry bit as ath10k reads them: MPDU start), per traffic class:
     LVO order: frames N next N gaps N (skipped N, widest N) late N again N reset N | parts N retry N err N
         | classes 0x.. | ind offload N frag N | turn: most N frames after N ms, N turns of 64+ | ring N
   next: the sequence number after the newest one; gaps / skipped: numbers jumped over; late: a number from before
   the newest one (skipped - late = never came); again: the newest number once more; reset: sixteen older numbers
   in a row, the count starts anew; parts: further parts of one frame (A-MSDU); retry: the retry bit; err: the
   descriptor says FCS / decrypt / length error; classes: the traffic classes seen (bit 16: frames without one);
   turn: the most frames one turn of the loop took and how long after the turn before.
3. DIAG lv:htt HEX sends an HTT message as it is (a statistics request: 03 + upload mask...), and the answer
   (STATS_CONF, kind 9) is printed in hex words: the firmware's own receive counters.

usage: python mk_wlanorder.py XNU_TREE   (after mk_wlanspacing.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


# ---- 1. the ring's size at run time
sub('''#define HTT_RING_SIZE       256
''', '''#define HTT_RING_MAX        2048                /* lavender (mk_wlanorder.py): entries at most; lv_wlan_rxbufs */
''')
sub('''static uint32_t htt_alloc, htt_state, htt_msgs, htt_msdus, htt_req_ms;
''', '''static uint32_t htt_alloc, htt_state, htt_msgs, htt_msdus, htt_req_ms;
static uint32_t htt_ring_n = 256, htt_bufs = 255;       /* ring entries (a power of two), buffers (mk_wlanorder.py) */
''')
sub('''	htt_alloc = (htt_alloc + 1) & (HTT_RING_SIZE - 1);
''', '''	htt_alloc = (htt_alloc + 1) & (htt_ring_n - 1);
''')
sub('''	for (uint32_t i = 0; i < HTT_RING_SIZE - 1; i++) {
		htt_post(htt_buf_pa + (uint64_t)i * HTT_BUF_SIZE);
	}
''', '''	for (uint32_t i = 0; i < htt_bufs; i++) {
		htt_post(htt_buf_pa + (uint64_t)i * HTT_BUF_SIZE);
	}
''')
sub('''	p = put16(p, HTT_RING_SIZE);
''', '''	p = put16(p, (uint16_t)htt_ring_n);
''')
sub('''	    b ? "ok" : "FAILED", HTT_RING_SIZE - 1, c ? "ok" : "FAILED");
''', '''	    b ? "ok" : "FAILED", htt_bufs, c ? "ok" : "FAILED");
''')
sub('''	uint64_t pa = 0;
	uint32_t ring = (HTT_RING_SIZE * 8 + 64 + 0xfff) & ~0xfffu;
	uint32_t bank = (HTT_MAX_PENDING_TX * HTT_EXT_DESC_SIZE + 0xfff) & ~0xfffu;

	if (htt_state != 0) {
		return;
	}
	if (htt_blk != NULL) {                      /* lavender (mk_wlanrecover.py): a restart */
		bzero(htt_blk, ring + bank + HTT_RING_SIZE * HTT_BUF_SIZE);
		pa = htt_ring_pa;
	} else {
		htt_blk = (uint8_t *)pool_alloc(ring + bank + HTT_RING_SIZE * HTT_BUF_SIZE, &pa);
	}
''', '''	uint64_t pa = 0;
	uint32_t ring;
	uint32_t bank = (HTT_MAX_PENDING_TX * HTT_EXT_DESC_SIZE + 0xfff) & ~0xfffu;

	if (htt_state != 0) {
		return;
	}
	if (htt_blk == NULL) {
		/* lavender (mk_wlanorder.py): as many buffers as ath10k keeps in the ring (HTT_RX_RING_FILL_LEVEL) */
		uint32_t want = 1023;
		(void)PE_parse_boot_argn("lv_wlan_rxbufs", &want, sizeof(want));
		htt_bufs = want < 63 ? 63 : want > HTT_RING_MAX - 1 ? HTT_RING_MAX - 1 : want;
		for (htt_ring_n = 64; htt_ring_n < htt_bufs + 1; htt_ring_n <<= 1) {
		}
	}
	ring = (htt_ring_n * 8 + 64 + 0xfff) & ~0xfffu;
	if (htt_blk != NULL) {                      /* lavender (mk_wlanrecover.py): a restart */
		bzero(htt_blk, ring + bank + htt_bufs * HTT_BUF_SIZE);
		pa = htt_ring_pa;
	} else {
		htt_blk = (uint8_t *)pool_alloc(ring + bank + htt_bufs * HTT_BUF_SIZE, &pa);
		if (htt_blk == NULL && htt_bufs > 255) {
			LOG("htt: the pool has no room for %u receive buffers, 255 then", htt_bufs);
			htt_bufs = 255;
			htt_ring_n = 256;
			ring = (htt_ring_n * 8 + 64 + 0xfff) & ~0xfffu;
			htt_blk = (uint8_t *)pool_alloc(ring + bank + htt_bufs * HTT_BUF_SIZE, &pa);
		}
	}
''')
sub('''	htt_idx = (volatile uint32_t *)(htt_blk + HTT_RING_SIZE * 8);
	htt_idx_pa = pa + HTT_RING_SIZE * 8;
''', '''	htt_idx = (volatile uint32_t *)(htt_blk + htt_ring_n * 8);
	htt_idx_pa = pa + htt_ring_n * 8;
''')
sub('''			if (pa < htt_buf_pa || pa >= htt_buf_pa + (uint64_t)HTT_RING_SIZE * HTT_BUF_SIZE ||
''', '''			if (pa < htt_buf_pa || pa >= htt_buf_pa + (uint64_t)htt_bufs * HTT_BUF_SIZE ||
''')
assert 'HTT_RING_SIZE' not in s

# ---- 2. the order of what arrives
sub('''static uint32_t rs_ppdu, rs_ht, rs_40, rs_sgi, rs_stbc, rs_agg, rs_leg, rs_other, rs_msdu, rs_mcs[8], rs_txc;
''', '''static uint32_t rs_ppdu, rs_ht, rs_40, rs_sgi, rs_stbc, rs_agg, rs_leg, rs_other, rs_msdu, rs_mcs[8], rs_txc;

/*
 * lavender (mk_wlanorder.py): do the frames of a traffic class arrive in the order of their sequence numbers
 * (the LVO line, lv_wlan_stat=1). From the receive descriptor, as ath10k reads it (the 802.11 header in the
 * payload has lost its QoS field to the native-wifi decapsulation): MPDU start info0 - retry bit 14, sequence
 * number bits 16-27 - and info1 bits 28-31, the traffic class; they stand in a frame's first part (MSDU end
 * info0 bit 14). Unicast data only: attention bit 2 group-addressed, 7 null data, 8 management, 9 control.
 */
static uint32_t ro_mpdu, ro_next, ro_same, ro_gaps, ro_skipped, ro_widest, ro_late, ro_dup, ro_reset, ro_retry, ro_err;
static uint32_t ro_offl, ro_frag, ro_tids;
static uint32_t ro_have, ro_most, ro_most_ms, ro_big;
static uint16_t ro_last[17];                    /* the newest number of each class (16: frames without one) */
static uint8_t ro_run[17];                      /* older numbers in a row */
static uint64_t ro_turn_abs;

static void
ro_note(const uint8_t *desc)
{
	uint32_t att, m0, m1, e0;
	memcpy(&att, desc + 4 * OFF_ATTENTION, 4);
	memcpy(&m0, desc + 4 * OFF_MPDU_START, 4);
	memcpy(&m1, desc + 4 * (OFF_MPDU_START + 2), 4);
	memcpy(&e0, desc + 4 * (OFF_MSDU_END + 4), 4);
	if (att & 0x78030000u) {
		ro_err++;                               /* FCS, decrypt, TKIP MIC, MPDU / MSDU length, overflow */
	}
	if (att & 0x00000384u) {
		return;
	}
	if (!(e0 & (1u << 14))) {
		ro_same++;                              /* one more part of the same frame (A-MSDU) */
		return;
	}
	uint32_t tid = (att & (1u << 6)) ? 16 : (m1 >> 28);
	uint16_t seq = (uint16_t)((m0 >> 16) & 0xFFFu);
	ro_mpdu++;
	ro_retry += (m0 >> 14) & 1u;
	ro_tids |= 1u << tid;
	if (!(ro_have & (1u << tid))) {
		ro_have |= 1u << tid;
		ro_last[tid] = seq;
		ro_next++;
		return;
	}
	uint32_t d = (uint32_t)(seq - ro_last[tid] - 1) & 0xFFFu;      /* 0: the number after the newest one */
	if (d < 2048) {
		if (d == 0) {
			ro_next++;
		} else {
			ro_gaps++;
			ro_skipped += d;
			ro_widest = d > ro_widest ? d : ro_widest;
		}
		ro_last[tid] = seq;
		ro_run[tid] = 0;
		return;
	}
	if (d == 0xFFFu) {
		ro_dup++;                               /* the newest number once more */
	} else {
		ro_late++;                              /* a number from before the newest one */
	}
	if (++ro_run[tid] >= 16) {                  /* nothing but older numbers: the sender began anew */
		ro_reset++;
		ro_last[tid] = seq;
		ro_run[tid] = 0;
	}
}
''')
sub('''	if (type == T2H_RX_IN_ORD_PADDR_IND && len >= 8) {
		uint16_t n;
		memcpy(&n, p + 6, 2);
''', '''	if (type == 0x09) {                         /* STATS_CONF: what DIAG lv:htt asked for (mk_wlanorder.py) */
		for (uint32_t o = 0; o + 4 <= len && o < 1600; o += 32) {
			uint32_t w[8] = {};
			memcpy(w, p + o, MIN(32u, len - o) & ~3u);
			LOG("htt stats +%u: %08x %08x %08x %08x %08x %08x %08x %08x", o, w[0], w[1], w[2], w[3], w[4], w[5], w[6], w[7]);
		}
		return;
	}
	if (type == T2H_RX_IN_ORD_PADDR_IND && len >= 8) {
		uint16_t n;
		memcpy(&n, p + 6, 2);
		ro_offl += (p[1] >> 5) & 1u;            /* (mk_wlanorder.py) */
		ro_frag += (p[1] >> 6) & 1u;
''')
sub('''				memcpy(&att, desc + 4 * OFF_ATTENTION, 4);
				rs_msdu++;
''', '''				memcpy(&att, desc + 4 * OFF_ATTENTION, 4);
				rs_msdu++;
				ro_note(desc);                          /* (mk_wlanorder.py) */
''')
sub('''		rs_ppdu = rs_ht = rs_40 = rs_sgi = rs_stbc = rs_agg = rs_leg = rs_other = rs_msdu = rs_txc = 0;
		bzero(rs_mcs, sizeof(rs_mcs));
''', '''		rs_ppdu = rs_ht = rs_40 = rs_sgi = rs_stbc = rs_agg = rs_leg = rs_other = rs_msdu = rs_txc = 0;
		bzero(rs_mcs, sizeof(rs_mcs));
		/* lavender (mk_wlanorder.py) */
		LOG("LVO order: frames %u next %u gaps %u (skipped %u, widest %u) late %u again %u reset %u | parts %u retry %u err %u | classes %#x | ind offload %u frag %u | turn: most %u frames after %u ms, %u turns of 64+ | ring %u",
		    ro_mpdu, ro_next, ro_gaps, ro_skipped, ro_widest, ro_late, ro_dup, ro_reset, ro_same, ro_retry, ro_err,
		    ro_tids, ro_offl, ro_frag, ro_most, ro_most_ms, ro_big, htt_bufs);
		ro_mpdu = ro_next = ro_same = ro_gaps = ro_skipped = ro_widest = ro_late = ro_dup = ro_reset = 0;
		ro_retry = ro_err = ro_offl = ro_frag = ro_tids = 0;
		ro_most = ro_most_ms = ro_big = 0;
''')
sub('''	(void)ce_poll();
	htt_poll();
''', '''	{
		/* lavender (mk_wlanorder.py): the most frames one turn took, and how long after the turn before */
		uint64_t now = mach_absolute_time(), ns = 0;
		uint32_t before = htt_msdus;
		(void)ce_poll();
		uint32_t took = htt_msdus - before;
		if (took > ro_most) {
			absolutetime_to_nanoseconds(now - ro_turn_abs, &ns);
			ro_most = took;
			ro_most_ms = ro_turn_abs != 0 ? (uint32_t)(ns / 1000000) : 0;
		}
		ro_big += took >= 64;
		ro_turn_abs = now;
	}
	htt_poll();
''')

# ---- 3. an HTT message from the host
sub('''	if (raw_kind != 0 || len > sizeof(raw_buf) || (kind != 1 && kind != 2)) {
''', '''	if (raw_kind != 0 || len > sizeof(raw_buf) || kind < 1 || kind > 3) {
''')
sub('''			LOG("t=%u ms: raw: wlfw request %#x, %u bytes: sent", g_ms, raw_id, raw_len);
		}
	}
''', '''			LOG("t=%u ms: raw: wlfw request %#x, %u bytes: sent", g_ms, raw_id, raw_len);
		}
	} else if (raw_kind == 3) {                 /* (mk_wlanorder.py) */
		bool ok = raw_len != 0 && htt_send(raw_buf, raw_len);
		LOG("t=%u ms: raw: htt message %#x, %u bytes: %s", g_ms, raw_buf[0], raw_len, ok ? "sent" : "NOT sent");
	}
''')
sub('''static volatile uint32_t raw_kind;              /* 0 none, 1 WMI, 2 WLFW */
''', '''static volatile uint32_t raw_kind;              /* 0 none, 1 WMI, 2 WLFW, 3 HTT (mk_wlanorder.py) */
''')
open(path, 'w', newline='').write(s)

path = f'{tree}/bsd/dev/sweet_usb.c'
s = open(path, newline='').read()
sub('''	} else if (strncmp(cmd, "lv:wlfw ", 8) == 0) {
		ud_raw(cmd + 8, 2);
''', '''	} else if (strncmp(cmd, "lv:wlfw ", 8) == 0) {
		ud_raw(cmd + 8, 2);
	} else if (strncmp(cmd, "lv:htt ", 7) == 0) {
		ud_raw_hex(cmd + 7);            /* (mk_wlanorder.py): DIAG, an HTT message as it is */
		int htt_busy = topaz_wlan_raw(3, 0, ud_raw_buf, ud_raw_len);
		printf("LV RAW htt, %u bytes: %s\\n", ud_raw_len, htt_busy == 0 ? "queued" : "BUSY");
		ud_raw_len = 0;
''')
open(path, 'w', newline='').write(s)
print('ok')
