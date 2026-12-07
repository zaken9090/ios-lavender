"""lavender: Wi-Fi throughput and signal (patch 1297).

User test 2026-12-07: joined, but fast.com shows very little, YouTube in Safari hardly loads, and the Wi-Fi icon
is grey with the lowest bars.

1. The modem watch loop (mk_modemidle.py) sleeps modem_idle_ms (8 ms) once glink has been quiet for 500 ms; Wi-Fi
   data goes over the copy engines, not glink, so during a download the radio was polled every 8 ms (16 CE messages
   and 16 TX frames per poll). Now Wi-Fi activity (HTT messages, frames in and out) counts as activity too:
   boot-arg lv_wlan_busy (default 1; 0 = as before).
2. lv_wlan_stat=1: a line a second while frames move -
     LVW t=.. rx N (B bytes) tx N done N fail N drop N | rx bad N big N | busy N etxq N cefull N step N ms
   (diagnostics, default 0).
3. Apple80211: NOISE (17) and RATE (8) were refused (EOPNOTSUPP), wifid asks both while joined. NOISE answers the
   RSSI layout with -lv_wlan_noise dBm (default 95), RATE req_val = lv_wlan_rate Mbit/s (default 72, HT20 MCS7).
   Each kind of request is logged again whenever its outcome changes (the 800-line cap hid what wifid asks once
   joined).

4. Measured (run wf1): the radio took 8-23 Mbit/s while fast.com said 2.6; in bursts all 64 HTT TX slots were
   waiting for completions and the 32-frame queue in front of them overflowed (up to 148 frames a second dropped,
   most of them TCP ACKs). TX slots 64 -> lv_wlan_txslots (default 256, at most 256), the queue 32 -> 128.
5. lv_wlan_stat=1 also prints TCP's view once a second (LVN: in-order, duplicate, out-of-order packets, ACKs sent,
   retransmissions) - how much of what arrives is goodput.

usage: python mk_wlanstat.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


T = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
patch(T, '''static uint32_t tx_sent, tx_done, tx_fail, tx_drop, rx_up;
''', '''static uint32_t tx_sent, tx_done, tx_fail, tx_drop, rx_up;
/* lavender (mk_wlanstat.py): what the watch loop counts as Wi-Fi activity, and the LVW line's counters */
static uint32_t rx_up_bytes, rx_bad, rx_big, lv_wlan_step;
static uint32_t lv_wlan_act(void) { return tx_sent + tx_done + rx_up + htt_msgs; }
''')
patch(T, '''	if (plen > 1600 - 0) {
		return;
	}''', '''	if (plen > 1600 - 0) {
		rx_big++;                               /* (mk_wlanstat.py) */
		return;
	}''')
patch(T, '''	if (len < hl + 8 || llc[0] != 0xAA || llc[1] != 0xAA || llc[2] != 0x03) {
		return;
	}''', '''	if (len < hl + 8 || llc[0] != 0xAA || llc[1] != 0xAA || llc[2] != 0x03) {
		rx_bad++;                               /* (mk_wlanstat.py) */
		return;
	}''')
patch(T, '''		rx_up++;
		topaz_wlan_rx_hook(e, 14 + plen);''', '''		rx_up++;
		rx_up_bytes += 14 + plen;
		topaz_wlan_rx_hook(e, 14 + plen);''')
patch(T, '''/* from the watch loop */
static void
radio_poll(unsigned ms)
{
	(void)ms;
''', '''/* lavender (mk_wlanstat.py): lv_wlan_stat=1, a line a second while Wi-Fi frames move (diagnostics) */
static void
lv_wlan_stat_tick(void)
{
	static int on = -1;
	static uint32_t next_ms, l_rx, l_rxb, l_tx, l_done, l_fail, l_drop, l_bad, l_big;
	if (on < 0) {
		on = 0;
		(void)PE_parse_boot_argn("lv_wlan_stat", &on, sizeof(on));
	}
	if (on == 0 || g_ms < next_ms) {
		return;
	}
	next_ms = g_ms + 1000;
	if (rx_up == l_rx && tx_sent == l_tx && tx_done == l_done && tx_drop == l_drop && rx_bad == l_bad && rx_big == l_big) {
		return;
	}
	uint32_t busy = 0, cefull = 0;
	for (uint32_t i = 0; i < TX_SLOTS; i++) {
		busy += (tx_busy >> i) & 1;
	}
	for (uint32_t c = 0; c < CE_COUNT; c++) {
		cefull += ce[c].tx_full;
	}
	LOG("LVW t=%u rx %u (%u bytes) tx %u done %u fail %u drop %u | rx bad %u big %u | busy %u etxq %u cefull %u step %u ms",
	    g_ms, rx_up - l_rx, rx_up_bytes - l_rxb, tx_sent - l_tx, tx_done - l_done, tx_fail - l_fail, tx_drop - l_drop,
	    rx_bad - l_bad, rx_big - l_big, busy, etxq_tail - etxq_head, cefull, lv_wlan_step);
	l_rx = rx_up;
	l_rxb = rx_up_bytes;
	l_tx = tx_sent;
	l_done = tx_done;
	l_fail = tx_fail;
	l_drop = tx_drop;
	l_bad = rx_bad;
	l_big = rx_big;
}

/* from the watch loop */
static void
radio_poll(unsigned ms)
{
	(void)ms;
	lv_wlan_stat_tick();
''')
patch(T, '''	(void)PE_parse_boot_argn("modem_idle_ms", &idle_ms, sizeof(idle_ms));
''', '''	(void)PE_parse_boot_argn("modem_idle_ms", &idle_ms, sizeof(idle_ms));
	uint32_t wlan_busy = 1;                     /* lavender (mk_wlanstat.py): Wi-Fi frames count as activity */
	(void)PE_parse_boot_argn("lv_wlan_busy", &wlan_busy, sizeof(wlan_busy));
''')
patch(T, '''		uint32_t act = g_rx_msgs + g_tx_msgs + (g_txq_tail - g_txq_head);
''', '''		uint32_t act = g_rx_msgs + g_tx_msgs + (g_txq_tail - g_txq_head) + (wlan_busy ? lv_wlan_act() : 0);
''')
patch(T, '''		IOSleep(step);
	}
	LOG("watch done''', '''		lv_wlan_step = step;
		IOSleep(step);
	}
	LOG("watch done''')

# 4. more TX slots (a bitmap of 4 words) and a longer queue
patch(T, '#define TX_SLOTS        64\n', '#define TX_SLOTS        256                 /* at most; lv_wlan_txslots (mk_wlanstat.py) */\n')
patch(T, 'static uint64_t tx_pool_pa, tx_busy;\n', '''static uint64_t tx_pool_pa, tx_busy[TX_SLOTS / 64];
static uint32_t tx_slots;
#define TXB_SET(i)      (tx_busy[(i) / 64] |= 1ull << ((i) % 64))
#define TXB_CLR(i)      (tx_busy[(i) / 64] &= ~(1ull << ((i) % 64)))
#define TXB_ISSET(i)    ((tx_busy[(i) / 64] >> ((i) % 64)) & 1)
''')
patch(T, '''	if (tx_pool == NULL) {
		tx_pool = (uint8_t *)pool_alloc(TX_SLOTS * TX_SLOT_SIZE, &tx_pool_pa);
	}''', '''	if (tx_pool == NULL) {
		tx_slots = TX_SLOTS;
		(void)PE_parse_boot_argn("lv_wlan_txslots", &tx_slots, sizeof(tx_slots));
		tx_slots = tx_slots < 8 ? 8 : tx_slots > TX_SLOTS ? TX_SLOTS : tx_slots;
		tx_pool = (uint8_t *)pool_alloc(tx_slots * TX_SLOT_SIZE, &tx_pool_pa);
	}''')
patch(T, '''	for (id = 0; id < TX_SLOTS && (tx_busy & (1ull << id)) != 0; id++) {
	}
	if (id == TX_SLOTS) {''', '''	for (id = 0; id < tx_slots && TXB_ISSET(id); id++) {
	}
	if (id == tx_slots) {''')
patch(T, '''	tx_busy |= 1ull << id;
''', '''	TXB_SET(id);
''')
patch(T, '''		if (id < TX_SLOTS) {
			tx_busy &= ~(1ull << id);''', '''		if (id < tx_slots) {
			TXB_CLR(id);''')
patch(T, '''	for (uint32_t i = 0; i < TX_SLOTS; i++) {
		busy += (tx_busy >> i) & 1;
	}''', '''	for (uint32_t i = 0; i < tx_slots; i++) {
		busy += TXB_ISSET(i);
	}''')
patch(T, '#define ETXQ 32\n', '#define ETXQ 128                                /* (mk_wlanstat.py: was 32) */\n')

# 5. TCP's view, from the net thread
TI = f'{tree}/bsd/netinet/tcp_input.c'
s2 = open(TI, newline='').read()
s2 += '''
/* lavender (mk_wlanstat.py): lv_wlan_stat=1 - TCP's view once a second while packets move (diagnostics) */
void lv_tcp_stat_line(void);

void
lv_tcp_stat_line(void)
{
	static uint32_t l_rp, l_rb, l_dp, l_pdp, l_oo, l_acks, l_rx, l_dack, l_bad;
	struct tcpstat *t = &tcpstat;

	if (t->tcps_rcvpack == l_rp && t->tcps_rcvduppack == l_dp && t->tcps_rcvoopack == l_oo &&
	    t->tcps_sndrexmitpack == l_rx && t->tcps_rcvdupack == l_dack) {
		return;
	}
	printf("LVN tcp: in %u (%u bytes) dup %u part-dup %u out-of-order %u bad-sum %u | acks out %u rexmit %u dup-acks in %u\\n",
	    t->tcps_rcvpack - l_rp, t->tcps_rcvbyte - l_rb, t->tcps_rcvduppack - l_dp, t->tcps_rcvpartduppack - l_pdp,
	    t->tcps_rcvoopack - l_oo, t->tcps_rcvbadsum - l_bad, t->tcps_sndacks - l_acks, t->tcps_sndrexmitpack - l_rx,
	    t->tcps_rcvdupack - l_dack);
	l_rp = t->tcps_rcvpack;
	l_rb = t->tcps_rcvbyte;
	l_dp = t->tcps_rcvduppack;
	l_pdp = t->tcps_rcvpartduppack;
	l_oo = t->tcps_rcvoopack;
	l_bad = t->tcps_rcvbadsum;
	l_acks = t->tcps_sndacks;
	l_rx = t->tcps_sndrexmitpack;
	l_dack = t->tcps_rcvdupack;
}
'''
open(TI, 'w', newline='\n').write(s2)
N = f'{tree}/bsd/dev/redwood_net.c'
patch(N, '''extern void RedwoodWLANStart(const char *interface, const uint8_t *address);  /* iokit/Kernel/RedwoodWLAN.cpp */
''', '''extern void RedwoodWLANStart(const char *interface, const uint8_t *address);  /* iokit/Kernel/RedwoodWLAN.cpp */
extern void lv_tcp_stat_line(void);           /* bsd/netinet/tcp_input.c (mk_wlanstat.py) */
#include <mach/mach_time.h>
''')
patch(N, '''	uint64_t said = 0, total;
	unsigned quiet = 0;
''', '''	uint64_t said = 0, total, stat_next = 0, now_ns;
	unsigned quiet = 0;
	int stat_on = 0;

	(void)PE_parse_boot_argn("lv_wlan_stat", &stat_on, sizeof(stat_on));   /* (mk_wlanstat.py) */
''')
patch(N, '''		delay_for_interval(quiet < 100 ? 2 : 10, NSEC_PER_MSEC);
''', '''		if (stat_on) {
			absolutetime_to_nanoseconds(mach_absolute_time(), &now_ns);
			if (now_ns >= stat_next) {
				stat_next = now_ns + NSEC_PER_SEC;
				lv_tcp_stat_line();
			}
		}
		delay_for_interval(quiet < 100 ? 2 : 10, NSEC_PER_MSEC);
''')

A = f'{tree}/bsd/dev/redwood_apple80211.c'
s = open(A, newline='').read()
if '#include <pexpert/pexpert.h>' not in s:
    i = s.index('#include <sys/')
    open(A, 'w', newline='\n').write(s[:i] + '#include <pexpert/pexpert.h>\n' + s[i:])
patch(A, '''	case 103:                               /* all of it, as a scan's result */
		error = state->phase != REDWOOD_STA_JOINED ? ENXIO : give_network(request, &state->bss);''',
      '''	case 17: {                              /* the noise floor, in the RSSI layout (mk_wlanstat.py, lv_wlan_noise) */
		int32_t noise = 95;
		(void)PE_parse_boot_argn("lv_wlan_noise", &noise, sizeof(noise));
		struct {
			uint32_t version, radios, unit;
			int32_t each[4], all, each_ext[4], all_ext;
		} answer = { .version = 1, .radios = 1, .each = { -noise }, .all = -noise, .each_ext = { -noise },
			     .all_ext = -noise };

		error = state->phase != REDWOOD_STA_JOINED ? ENXIO : give(request, &answer, sizeof(answer));
		break;
	}
	case 8: {                               /* the transmit rate, Mbit/s, in the value (mk_wlanstat.py, lv_wlan_rate) */
		int32_t rate = 72;
		(void)PE_parse_boot_argn("lv_wlan_rate", &rate, sizeof(rate));
		if (state->phase != REDWOOD_STA_JOINED) {
			error = ENXIO;
		} else {
			request->req_val = rate;
		}
		break;
	}
	case 103:                               /* all of it, as a scan's result */
		error = state->phase != REDWOOD_STA_JOINED ? ENXIO : give_network(request, &state->bss);''')
patch(A, '''	unsigned times, answered;
	int last_error;
} kinds[96];''', '''	unsigned times, answered;
	int last_error, last;                   /* last: the outcome of the latest one (mk_wlanstat.py) */
} kinds[96];''')
patch(A, '''static void
note(const struct apple80211req *request, bool is_set, int error)
{
	unsigned i;
''', '''static bool
note(const struct apple80211req *request, bool is_set, int error)
{
	unsigned i;
	bool changed = false;                   /* a new kind, or another outcome than last time (mk_wlanstat.py) */
''')
patch(A, '''		kinds[i].times++;
		kinds[i].answered += error == 0;
		kinds[i].last_error = error != 0 ? error : kinds[i].last_error;
	}
	lck_mtx_unlock(&apple80211_lock);
}''', '''		kinds[i].times++;
		kinds[i].answered += error == 0;
		kinds[i].last_error = error != 0 ? error : kinds[i].last_error;
		changed = kinds[i].times == 1 || kinds[i].last != error;
		kinds[i].last = error;
	}
	lck_mtx_unlock(&apple80211_lock);
	return changed;
}''')
patch(A, '''	static unsigned said;
	struct apple80211req *request = data;''', '''	static unsigned said, said_changed;
	struct apple80211req *request = data;''')
patch(A, '''	note(request, is_set, error);
	/* (a request that is repeated for ever is said a few hundred times) */
	if (said < 800) {
		said++;''', '''	bool changed = note(request, is_set, error);
	/* (a request that is repeated for ever is said a few hundred times; a changed outcome always, up to 400) */
	if (said < 800 || (changed && said_changed < 400)) {
		said_changed += said >= 800;
		said++;''')
print('ok')
