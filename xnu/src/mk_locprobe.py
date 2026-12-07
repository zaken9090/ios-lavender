"""lavender: probe of the modem's GNSS over QMI LOC (patch 1294, lv_loc_probe), GPS step 0.

iOS's locationd wants QMI PDS (0x06, Apple's extended flavour, see mk_pdsemu.py); this modem has only LOC (0x10).
Before a PDS player is built on LOC, this checks that the modem's GNSS works at all: with lv_loc_probe=N the kernel
opens its own QRTR port to LOC lv_loc_delay s (default 40) after LOC appears, registers for position, SV info,
NMEA, engine and fix-session events (0x21), starts a periodic 1 s session (0x22) and stops it (0x23) after N s.
It logs the replies, the engine state, every 5th SV report (satellites seen, with SNR, best SNR, used in fix),
the number of NMEA sentences and each position report's status with the position rounded to 0.01 degree
(about 1 km; the log stays local) and the horizontal uncertainty. No floating point: IEEE bits are scaled by hand.

usage: python mk_locprobe.py XNU_TREE   (after mk_pdsemu.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


tm = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
patch(tm, '''/* ---------------------------------------------------------------- QMUX bridge (xnu/src/mk_qmux.py) */''',
      '''/* ---------------------------------------------------------------- LOC probe (xnu/src/mk_locprobe.py) */
#define PORT_LOCP           0x6100
static uint32_t loc_start_ms, loc_stop_ms, loc_svs, loc_nmea, loc_fixes;
static uint16_t loc_txn;
static uint8_t loc_stage;                       /* 0 idle, 1 started, 2 stopped */

/* an IEEE float (dbl 0) or double (dbl 1) times mul, as an integer (|value * mul| < 2^62) */
static int64_t
loc_fx(uint64_t b, bool dbl, int64_t mul)
{
	int e;
	uint64_t m;
	bool neg;
	if (dbl) {
		neg = (b >> 63) != 0;
		e = (int)((b >> 52) & 0x7ff);
		if (e == 0) {
			return 0;
		}
		m = ((b & ((1ull << 52) - 1)) | (1ull << 52)) >> 21;
		e = e - 1075 + 21;
	} else {
		neg = (b >> 31) & 1;
		e = (int)((b >> 23) & 0xff);
		if (e == 0) {
			return 0;
		}
		m = (b & 0x7fffff) | 0x800000;
		e -= 150;
	}
	uint64_t v = m * (uint64_t)mul;
	if (e < 0) {
		v = -e >= 64 ? 0 : v >> -e;
	} else {
		v = e >= 20 ? ~0ull >> 2 : v << e;
	}
	return neg ? -(int64_t)v : (int64_t)v;
}

static const uint8_t *
loc_tlv(const uint8_t *d, uint32_t len, uint8_t type, uint16_t *l)
{
	for (uint32_t at = 7; at + 3 <= len;) {
		uint16_t tl;
		memcpy(&tl, d + at + 1, 2);
		if (at + 3 + tl > len) {
			break;
		}
		if (d[at] == type) {
			*l = tl;
			return d + at + 3;
		}
		at += 3u + tl;
	}
	return NULL;
}

static void
loc_req(uint16_t msg, const uint8_t *tlvs, uint16_t tlen)
{
	uint8_t q[7 + 64];
	if (tlen > 64 || loc_node == ~0u) {
		return;
	}
	loc_txn++;
	q[0] = 0;
	memcpy(q + 1, &loc_txn, 2);
	memcpy(q + 3, &msg, 2);
	memcpy(q + 5, &tlen, 2);
	memcpy(q + 7, tlvs, tlen);
	qrtr_send(QRTR_TYPE_DATA, PORT_LOCP, loc_node, loc_port, q, 7u + tlen);
}

static void
loc_rx(const uint8_t *d, uint32_t len)
{
	if (len < 7) {
		return;
	}
	uint16_t msg, l = 0;
	memcpy(&msg, d + 3, 2);
	const uint8_t *v;
	if (d[0] == 2) {                                    /* response: result TLV 2 */
		v = loc_tlv(d, len, 2, &l);
		LOG("t=%u ms: loc: resp %#x result %u err %u", g_ms, msg, v != NULL && l >= 4 ? v[0] | v[1] << 8 : 0xffff,
		    v != NULL && l >= 4 ? v[2] | v[3] << 8 : 0xffff);
		return;
	}
	switch (msg) {
	case 0x24: {                                        /* position report */
		uint32_t st = 0;
		uint64_t lat = 0, lon = 0;
		uint32_t hu = 0;
		if ((v = loc_tlv(d, len, 0x01, &l)) != NULL && l >= 4) memcpy(&st, v, 4);
		if ((v = loc_tlv(d, len, 0x10, &l)) != NULL && l >= 8) memcpy(&lat, v, 8);
		if ((v = loc_tlv(d, len, 0x11, &l)) != NULL && l >= 8) memcpy(&lon, v, 8);
		if ((v = loc_tlv(d, len, 0x12, &l)) != NULL && l >= 4) memcpy(&hu, v, 4);
		if (loc_fixes++ < 20 || loc_fixes % 30 == 0) {
			int64_t la = loc_fx(lat, true, 100), lo = loc_fx(lon, true, 100);
			LOG("t=%u ms: loc: position %u status %u, %lld.%02lld %lld.%02lld (0.01 deg), unc %lld m", g_ms, loc_fixes, st,
			    la / 100, (la < 0 ? -la : la) % 100, lo / 100, (lo < 0 ? -lo : lo) % 100, loc_fx(hu, false, 1));
		}
		break;
	}
	case 0x25: {                                        /* GNSS SV info: u8 n, 28-byte elements */
		if ((v = loc_tlv(d, len, 0x10, &l)) == NULL || l < 1 || loc_svs++ % 5 != 0) {
			break;
		}
		uint32_t n = v[0], seen = 0, used = 0;
		int64_t best = 0;
		for (uint32_t i = 0; i < n && 1 + 28 * (i + 1) <= l; i++) {
			const uint8_t *e = v + 1 + 28 * i;
			uint32_t snr, stat;
			memcpy(&snr, e + 24, 4);
			memcpy(&stat, e + 11, 4);
			int64_t s10 = loc_fx(snr, false, 10);
			seen += s10 > 0;
			used += stat == 3;
			best = MAX(best, s10);
		}
		LOG("t=%u ms: loc: sv report %u: %u listed, %u with SNR, %u tracked/used, best %lld.%lld dB-Hz", g_ms, loc_svs, n, seen,
		    used, best / 10, best % 10);
		break;
	}
	case 0x26:                                          /* NMEA: GSV satellites and SNR, GGA fix quality (no position) */
		loc_nmea++;
		if ((v = loc_tlv(d, len, 0x01, &l)) != NULL && l >= 10 && v[0] == '$') {
			static uint32_t gsv_view, gsv_snr, gsv_best, gga_q, gga_used, last_ms;
			uint32_t field = 0, num = 0;
			bool gsv = v[3] == 'G' && v[4] == 'S' && v[5] == 'V', gga = v[3] == 'G' && v[4] == 'G' && v[5] == 'A';
			bool digits = false;
			for (uint32_t i = 6; i <= l && (gsv || gga); i++) {
				char ch = i < l ? (char)v[i] : ',';
				if (ch >= '0' && ch <= '9') {
					num = num * 10 + (uint32_t)(ch - '0');
					digits = true;
					continue;
				}
				if (ch != ',' && ch != '*' && ch != 0) {
					continue;
				}
				if (gsv && field == 3 && digits && v[1] == 'G' && v[2] == 'P') {
					gsv_view = num;                             /* GPS satellites in view */
				}
				if (gsv && field >= 7 && (field - 7) % 4 == 0 && digits && num > 0) {
					gsv_snr++;
					gsv_best = MAX(gsv_best, num);
				}
				if (gga && field == 6 && digits) {
					gga_q = num;
				}
				if (gga && field == 7 && digits) {
					gga_used = num;
				}
				field++;
				num = 0;
				digits = false;
				if (ch == '*' || ch == 0) {
					break;
				}
			}
			if (g_ms >= last_ms + 10000) {
				LOG("t=%u ms: loc: nmea %u: GGA quality %u, %u used; GPS in view %u; SNR > 0 in %u GSV entries, best %u dB-Hz", g_ms,
				    loc_nmea, gga_q, gga_used, gsv_view, gsv_snr, gsv_best);
				last_ms = g_ms;
				gsv_snr = 0;
				gsv_best = 0;
			}
		}
		break;
	case 0x2b:
		if ((v = loc_tlv(d, len, 0x01, &l)) != NULL && l >= 4) {
			LOG("t=%u ms: loc: engine state %u (1 on, 2 off)", g_ms, v[0]);
		}
		break;
	default:
		LOG("t=%u ms: loc: indication %#x, %u bytes", g_ms, msg, len);
		break;
	}
}

static void
loc_poll(void)
{
	static uint32_t secs = 2, delay = 40;
	if (secs == 2) {
		secs = 0;
		PE_parse_boot_argn("lv_loc_probe", &secs, sizeof(secs));
		PE_parse_boot_argn("lv_loc_delay", &delay, sizeof(delay));
		secs = secs == 2 ? 3 : secs;
	}
	if (secs == 0 || loc_node == ~0u) {
		return;
	}
	if (loc_stage == 0 && g_ms >= loc_seen_ms + delay * 1000) {
		uint8_t t[32];
		uint16_t n = 0;
		uint64_t mask = 0x187;                          /* position, SV info, NMEA, engine state, fix session state */
		t[n++] = 0x01; t[n++] = 8; t[n++] = 0; memcpy(t + n, &mask, 8); n += 8;
		loc_req(0x21, t, n);
		n = 0;
		uint32_t rec = 1, acc = 3, inter = 1, ms = 1000;
		t[n++] = 0x01; t[n++] = 1; t[n++] = 0; t[n++] = 1;                  /* session 1 */
		t[n++] = 0x10; t[n++] = 4; t[n++] = 0; memcpy(t + n, &rec, 4); n += 4;   /* periodic */
		t[n++] = 0x11; t[n++] = 4; t[n++] = 0; memcpy(t + n, &acc, 4); n += 4;   /* high accuracy */
		t[n++] = 0x12; t[n++] = 4; t[n++] = 0; memcpy(t + n, &inter, 4); n += 4; /* intermediate reports */
		t[n++] = 0x13; t[n++] = 4; t[n++] = 0; memcpy(t + n, &ms, 4); n += 4;    /* every 1 s */
		loc_req(0x22, t, n);
		loc_stage = 1;
		loc_start_ms = g_ms;
		loc_stop_ms = g_ms + secs * 1000;
		LOG("t=%u ms: loc: probe started for %u s (lv_loc_probe)", g_ms, secs);
	} else if (loc_stage == 1 && g_ms >= loc_stop_ms) {
		uint8_t t[4] = { 0x01, 1, 0, 1 };
		loc_req(0x23, t, 4);
		loc_stage = 2;
		LOG("t=%u ms: loc: probe stopped: %u SV reports, %u NMEA, %u positions", g_ms, loc_svs, loc_nmea, loc_fixes);
	}
}

/* ---------------------------------------------------------------- QMUX bridge (xnu/src/mk_qmux.py) */''')
patch(tm, '''			q_srv[q_srv_count].port = c->d;
			q_srv_count++;
		}''', '''			q_srv[q_srv_count].port = c->d;
			q_srv_count++;
		}
		if (c->a == 0x10 && loc_node == ~0u) {      /* QMI LOC (mk_locprobe.py) */
			loc_node = c->c;
			loc_port = c->d;
			loc_seen_ms = g_ms;
		}''')
patch(tm, '''static unsigned q_srv_count,''', '''static uint32_t loc_node = ~0u, loc_port, loc_seen_ms;       /* QMI LOC server (mk_locprobe.py) */
static unsigned q_srv_count,''')
patch(tm, '''static void qmux_pump(void);
''', '''static void qmux_pump(void);
static void loc_poll(void);
''')
patch(tm, '''		qmux_pump();
''', '''		qmux_pump();
		loc_poll();
''')
patch(tm, '''	if (dst_port >= PORT_QMUX && dst_port < PORT_QMUX + QMUX_CLIENTS) {
		unsigned i = dst_port - PORT_QMUX;''', '''	if (dst_port == PORT_LOCP) {                    /* lavender (mk_locprobe.py) */
		loc_rx(data, len);
		return true;
	}
	if (dst_port >= PORT_QMUX && dst_port < PORT_QMUX + QMUX_CLIENTS) {
		unsigned i = dst_port - PORT_QMUX;''')
print('ok')
