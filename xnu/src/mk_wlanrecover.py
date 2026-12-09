"""lavender: Wi-Fi comes back after a restart of the WLAN firmware (patch 1335).

When the WLAN part of the modem restarts ("WLFW back on port ..: handshake again"), the QMI handshake was
done again up to mission mode, but the radio above it kept its old state: ce_start() returned at once
("ce_up"), the copy-engine rings were not programmed again, HTC / WMI / HTT believed they were connected and
the station believed it was joined or idle with a firmware that had never heard of it. Every scan and join
after that ended with 60 (timeout): no Wi-Fi until the next boot (runs look1x, va5, pv0, pv7, pw1b, pl1, pl0,
plp, wk2: each time after the access point ended the link; patch 1336 removes that cause, any other restart
of the firmware is left).

Now the restart resets the radio (wlan_radio_reset): copy engines off until mission mode, HTC endpoints, the
WMI queue and its ready flags, HTT, the scanner, the transmit slots; the link is reported down (or a join in
progress ends with ENETDOWN). After "WLAN ON (mission mode)" ce_start() programs the rings again and the
firmware's HTC READY starts the same chain as at boot (HTC -> WMI INIT -> HTT -> vdev -> scan). The host
memory of the first start is used again (rings, WMI chunks, HTT block), zeroed. Tested with
lv_wlan_deauth_test=40 before patch 1336 (runs dt2, dt3, td1, td9): joined again 23-25 s after the restart.

usage: python mk_wlanrecover.py XNU_TREE   (after mk_wlankeep.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static void w_assoc_mgmt_rx(const uint8_t *f, uint32_t len);
''', '''static void w_assoc_mgmt_rx(const uint8_t *f, uint32_t len);
static void wlan_radio_reset(void);                              /* lavender: mk_wlanrecover.py */
''')

sub('''		w_cap_tries = 0;
		w_cap_retry_ms = 0;
	}
	w_node = node;
''', '''		w_cap_tries = 0;
		w_cap_retry_ms = 0;
		wlan_radio_reset();                     /* lavender: mk_wlanrecover.py */
	}
	w_node = node;
''')

# the copy engines: map and allocate once, program every time
sub('''	ce_regs = (volatile uint8_t *)ml_io_map(CE_PA, (CE_COUNT + 1) * 0x1000);
	ce_shadow = (volatile uint8_t *)ml_io_map(SHADOW_PA, 0x1000);
''', '''	static uint8_t *ce_va;                      /* lavender (mk_wlanrecover.py): kept for a restart */
	static uint64_t ce_va_pa;
	if (ce_regs == NULL) {
		ce_regs = (volatile uint8_t *)ml_io_map(CE_PA, (CE_COUNT + 1) * 0x1000);
		ce_shadow = (volatile uint8_t *)ml_io_map(SHADOW_PA, 0x1000);
	}
''')
sub('''	uint8_t *va = (uint8_t *)pool_alloc(off, &pa);
	if (ce_regs == NULL || ce_shadow == NULL || va == NULL) {
''', '''	if (ce_va == NULL) {
		ce_va = (uint8_t *)pool_alloc(off, &ce_va_pa);
	} else {
		bzero(ce_va, off);
	}
	uint8_t *va = ce_va;
	pa = ce_va_pa;
	if (ce_regs == NULL || ce_shadow == NULL || va == NULL) {
''')

# WMI INIT: the same host memory again
sub('''	if (total != 0 && (total > MAX_MEM_TOTAL || pool_alloc(total, &pa) == NULL)) {
		LOG("wmi: host memory %u bytes not given", total);
		n = 0;
	}
''', '''	static uint8_t *chunk_va;                   /* lavender (mk_wlanrecover.py): kept for a restart */
	static uint64_t chunk_pa;
	static uint32_t chunk_total;
	if (total != 0 && chunk_va != NULL && chunk_total == total) {
		bzero(chunk_va, total);
		pa = chunk_pa;
	} else if (total != 0 && (total > MAX_MEM_TOTAL || (chunk_va = (uint8_t *)pool_alloc(total, &pa)) == NULL)) {
		LOG("wmi: host memory %u bytes not given", total);
		n = 0;
	} else {
		chunk_pa = pa;
		chunk_total = total;
	}
''')

# HTT: the same block again
sub('''	htt_blk = (uint8_t *)pool_alloc(ring + bank + HTT_RING_SIZE * HTT_BUF_SIZE, &pa);
	if (htt_blk == NULL) {
''', '''	if (htt_blk != NULL) {                      /* lavender (mk_wlanrecover.py): a restart */
		bzero(htt_blk, ring + bank + HTT_RING_SIZE * HTT_BUF_SIZE);
		pa = htt_ring_pa;
	} else {
		htt_blk = (uint8_t *)pool_alloc(ring + bank + HTT_RING_SIZE * HTT_BUF_SIZE, &pa);
	}
	if (htt_blk == NULL) {
''')

sub('''/* from the watch loop */
static void
radio_poll(unsigned ms)
''', '''/* lavender (mk_wlanrecover.py): the WLAN firmware restarted; forget what the old one knew */
static void
wlan_radio_reset(void)
{
	if (!ce_up) {
		return;                                 /* the radio was not running */
	}
	LOG("t=%u ms: wlan: the firmware restarted (station state %u%s): the radio starts again after mission mode",
	    g_ms, s_state, scanning ? ", scanning" : "");
	ce_up = false;                              /* no copy-engine access before mission mode */
	bzero(ep, sizeof(ep));
	wmi_eid = htt_eid = 0xFF;
	htc_ready = htc_setup = false;
	wmiq_head = wmiq_tail = 0;
	wmi_init_sent = wmi_ready = wmi_seen_bmap = wmi_seen_reqs = false;
	wmi_nreq = 0;
	htt_state = 0;
	htt_alloc = 0;
	bzero(tx_busy, sizeof(tx_busy));
	if (scanning) {
		api_scans_done++;                       /* whoever waits for that scan */
	}
	scan_started = scanning = false;
	next_scan_ms = 0;
	if (s_state == S_UP) {
		w_link(false);
	} else if (s_state != S_IDLE) {
		s_result = ENETDOWN;
		s_join_done++;
	}
	s_state = S_IDLE;
	s_ptk_set = false;
}

/* from the watch loop */
static void
radio_poll(unsigned ms)
''')
open(path, 'w', newline='\n').write(s)
print('mk_wlanrecover: ok')
