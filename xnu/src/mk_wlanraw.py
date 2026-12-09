"""lavender: raw commands to the WLAN firmware from the host, and a stop point in the radio's start (patch 1337).

Diagnostics for "the modem DSP never sleeps once the WLAN firmware is in mission mode" (PLAN-DRIVERS 17): one
boot can try many firmware commands while the `mss A N` column of the LVM line shows whether the modem starts
to shut down.

  lv:raw+ HEX          append bytes to the payload (a USB command is 63 characters)
  lv:wmi ID [HEX]      send WMI command ID with the payload (TLVs, without the 4-byte command header)
  lv:wlfw ID [HEX]     send WLFW (QMI) request ID with the payload (QMI TLVs)
  for 3 s after each, every WMI event is logged (id, length, first bytes); WLFW answers are logged anyway

  lv_wlan_stage=N (default 9): how far the radio starts after mission mode
     2 copy engines only (HTC READY not answered)   3 HTC connected, no WMI INIT
     4 WMI ready, no HTT                            5 HTT configured, no vdev / scan     9 everything

usage: python mk_wlanraw.py XNU_TREE   (after mk_wlanteardown.py)
"""
import sys

tree = sys.argv[1]


def patch(rel, subs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (rel, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('iokit/Kernel/arm/TopazModem.cpp', [
    ('''static bool htc_ready, htc_setup;
''', '''static bool htc_ready, htc_setup;

/* lavender (mk_wlanraw.py): diagnostics - boot-arg lv_wlan_stage, raw commands from the host */
static uint32_t
w_stage(void)
{
	static uint32_t st = ~0u;
	if (st == ~0u) {
		st = 9;
		(void)PE_parse_boot_argn("lv_wlan_stage", &st, sizeof(st));
	}
	return st;
}
static volatile uint32_t raw_kind;              /* 0 none, 1 WMI, 2 WLFW */
static uint32_t raw_id, raw_len, raw_log_until;
static uint8_t raw_buf[256];
'''),
    ('''			htc_connect(SVC_HTT_DATA);          /* ath10k_core_start: htt, then wmi */
''', '''			if (w_stage() >= 3) {               /* lavender: mk_wlanraw.py */
				htc_connect(SVC_HTT_DATA);      /* ath10k_core_start: htt, then wmi */
			}
'''),
    ('''		if (!wmi_init_sent) {
			wmi_send_init();
		}
''', '''		if (!wmi_init_sent && w_stage() >= 4) {         /* lavender: mk_wlanraw.py */
			wmi_send_init();
		}
'''),
    ('''		if (wmi_ready) {
			htt_start();                        /* the host rx ring first, then the scan */
		}
''', '''		if (wmi_ready && w_stage() >= 5) {              /* lavender: mk_wlanraw.py */
			htt_start();                        /* the host rx ring first, then the scan */
		}
'''),
    ('''	if (scan_started) {
		return;
	}
	scan_started = true;
''', '''	if (scan_started || w_stage() < 9) {            /* lavender: mk_wlanraw.py */
		return;
	}
	scan_started = true;
'''),
    ('''	memcpy(&id, d, 4);
	id &= 0xFFFFFF;
	switch (id) {
	case WMI_EV_SERVICE_AVAILABLE: {
''', '''	memcpy(&id, d, 4);
	id &= 0xFFFFFF;
	if (g_ms < raw_log_until) {                 /* lavender: mk_wlanraw.py */
		uint8_t h[16] = {};
		memcpy(h, d + 4, MIN(len - 4, (uint32_t)sizeof(h)));
		LOG("t=%u ms: raw: wmi event %#x, %u bytes: %02x%02x%02x%02x %02x%02x%02x%02x %02x%02x%02x%02x %02x%02x%02x%02x", g_ms, id,
		    len - 4, h[0], h[1], h[2], h[3], h[4], h[5], h[6], h[7], h[8], h[9], h[10], h[11], h[12], h[13], h[14], h[15]);
	}
	switch (id) {
	case WMI_EV_SERVICE_AVAILABLE: {
'''),
    ('''/* from the watch loop */
static void
radio_poll(unsigned ms)
{
	(void)ms;
	lv_wlan_stat_tick();
''', '''/* lavender (mk_wlanraw.py): a raw command from the host (lv:wmi, lv:wlfw), sent from the modem's loop */
extern "C" int
topaz_wlan_raw(uint32_t kind, uint32_t id, const uint8_t *d, uint32_t len)
{
	if (raw_kind != 0 || len > sizeof(raw_buf) || (kind != 1 && kind != 2)) {
		return EBUSY;
	}
	memcpy(raw_buf, d, len);
	raw_len = len;
	raw_id = id;
	raw_kind = kind;
	return 0;
}

static void
raw_pump(void)
{
	if (raw_kind == 1) {
		bool ok = wmi_send(raw_id, raw_buf, raw_len);
		LOG("t=%u ms: raw: wmi command %#x, %u bytes: %s", g_ms, raw_id, raw_len, ok ? "sent" : "NOT sent");
	} else if (raw_kind == 2) {
		struct wmsg m;
		if (wm_new(&m, (uint16_t)raw_id)) {
			memcpy(m.b + m.n, raw_buf, raw_len);
			m.n += raw_len;
			wm_send(&m);
			LOG("t=%u ms: raw: wlfw request %#x, %u bytes: sent", g_ms, raw_id, raw_len);
		}
	}
	if (raw_kind != 0) {
		raw_log_until = g_ms + 3000;
		raw_kind = 0;
	}
}

/* from the watch loop */
static void
radio_poll(unsigned ms)
{
	(void)ms;
	lv_wlan_stat_tick();
	raw_pump();                                 /* lavender: mk_wlanraw.py */
'''),
])

patch('bsd/dev/sweet_usb.c', [
    ('''static void
ud_poke(const char *arg)
{
''', '''/* lavender (mk_wlanraw.py): lv:raw+ HEX, lv:wmi ID [HEX], lv:wlfw ID [HEX] */
extern int topaz_wlan_raw(uint32_t kind, uint32_t id, const uint8_t *d, uint32_t len);   /* TopazModem.cpp */
static uint8_t ud_raw_buf[256];
static uint32_t ud_raw_len;

static int
ud_nibble(char c)
{
	return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
}

static void
ud_raw_hex(const char *s)
{
	for (;;) {
		while (*s == ' ') {
			s++;
		}
		int hi = ud_nibble(s[0]), lo = hi < 0 ? -1 : ud_nibble(s[1]);
		if (lo < 0 || ud_raw_len >= sizeof(ud_raw_buf)) {
			break;
		}
		ud_raw_buf[ud_raw_len++] = (uint8_t)(hi << 4 | lo);
		s += 2;
	}
}

static void
ud_raw(const char *arg, uint32_t kind)
{
	uint64_t id = 0;
	const char *rest = ud_hex(arg, &id);
	if (rest == NULL) {
		printf("LV USB: bad lv:%s (ID [HEX])\\n", kind == 1 ? "wmi" : "wlfw");
	} else {
		ud_raw_hex(rest);
		int r = topaz_wlan_raw(kind, (uint32_t)id, ud_raw_buf, ud_raw_len);
		printf("LV RAW %s %#x, %u bytes: %s\\n", kind == 1 ? "wmi" : "wlfw", (uint32_t)id, ud_raw_len, r == 0 ? "queued" : "BUSY");
	}
	ud_raw_len = 0;
}

static void
ud_poke(const char *arg)
{
'''),
    ('''	} else if (strncmp(cmd, "lv:poke ", 8) == 0) {
''', '''	} else if (strncmp(cmd, "lv:raw+ ", 8) == 0) {
		ud_raw_hex(cmd + 8);            /* (mk_wlanraw.py) */
	} else if (strncmp(cmd, "lv:wmi ", 7) == 0) {
		ud_raw(cmd + 7, 1);
	} else if (strncmp(cmd, "lv:wlfw ", 8) == 0) {
		ud_raw(cmd + 8, 2);
	} else if (strncmp(cmd, "lv:poke ", 8) == 0) {
'''),
])
print('mk_wlanraw: ok')
