"""lavender: PDS (0x06) position reports for locationd from the modem's QMI LOC, step 2 (patch 1295, lv_pds=1).

Step 1 (mk_pdsemu.py) plays PDS for locationd's CLQmiPdsManager; this patch drives the modem's GNSS through QMI LOC
when locationd asks for tracking and hands the fixes on as PDS event reports:

- locationd's PDS tracking requests are followed: SET_GPS_SERVICE_STATE (0x21, TLV 1 = on) and
  SET_AUTO_TRACKING_STATE (0x31, TLV 1 = on). Both on = a LOC session is wanted.
- loc_poll then registers LOC events (position, engine state, fix session state) and starts LOC session 2 (periodic,
  1 s, high accuracy, intermediate reports), on its own client port next to the probe's; stops it when tracking ends.
- every LOC position report (0x24) becomes a PDS EVENT_REPORT indication (0x01) with TLV 0x12 (session status: 0 done,
  1 in progress) and, for a finished fix, TLV 0x13 - the 105-byte parsed position locationd's
  CLQmiPdsManager::unpackTlvToFixData reads: valid mask u32; year u16, month, weekday, day, hour, minute, second u8,
  ms u16; leap seconds u8; UTC ms u64; time uncertainty u32 (ms); latitude, longitude double; altitude WGS84, MSL,
  horizontal speed, vertical speed, heading, horizontal uncertainty circular, semi-major, semi-minor, azimuth,
  vertical uncertainty, horizontal and vertical speed uncertainty float; horizontal confidence u8; PDOP, HDOP,
  VDOP float; operating mode u8. Valid bits in that order (0x1 calendar ... 0x400000 mode).
- lv_pds_fix=0 sends only the session status (no positions).

The fix values are copied bit for bit (IEEE float/double in both services); no position is logged (count only).

usage: python mk_pdsloc.py XNU_TREE   (after mk_pdsemu.py and mk_locprobe.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


tm = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
patch(tm, '''/* ---------------------------------------------------------------- LOC probe (xnu/src/mk_locprobe.py) */
#define PORT_LOCP           0x6100''', '''/* ---------------------------------------------------------------- LOC probe (xnu/src/mk_locprobe.py) */
#define PORT_LOCP           0x6100
#define PORT_LOCPDS         0x6101              /* the PDS bridge's LOC client (mk_pdsloc.py) */
static void pdsloc_fix(const uint8_t *d, uint32_t len);
static void qmux_deliver(unsigned chan, uint8_t svc, uint8_t cid, const uint8_t *sdu, uint32_t len);''')

# loc_req gets a port argument (the probe keeps PORT_LOCP)
patch(tm, '''static void
loc_req(uint16_t msg, const uint8_t *tlvs, uint16_t tlen)
{''', '''static void
loc_req_on(uint16_t port, uint16_t msg, const uint8_t *tlvs, uint16_t tlen)
{''')
patch(tm, '''	qrtr_send(QRTR_TYPE_DATA, PORT_LOCP, loc_node, loc_port, q, 7u + tlen);
}''', '''	qrtr_send(QRTR_TYPE_DATA, port, loc_node, loc_port, q, 7u + tlen);
}

static void
loc_req(uint16_t msg, const uint8_t *tlvs, uint16_t tlen)
{
	loc_req_on(PORT_LOCP, msg, tlvs, tlen);
}''')

patch(tm, '''static void
loc_poll(void)
{''', '''/* ---- PDS bridge (mk_pdsloc.py): locationd's tracking state, the LOC session behind it, fixes as PDS reports */
static uint8_t pdsloc_chan = 0xff, pdsloc_cid, pdsloc_on, pdsloc_auto, pdsloc_run;
static uint32_t pdsloc_fixes, pdsloc_reports, pdsloc_sendfix = 2;

static void
pdsloc_req(unsigned chan, uint8_t cid, uint16_t msg, const uint8_t *sdu, uint32_t len)
{
	uint16_t l = 0;
	const uint8_t *v = loc_tlv(sdu, len, 0x01, &l);
	pdsloc_chan = (uint8_t)chan;
	pdsloc_cid = cid;
	if (msg == 0x21 && v != NULL && l >= 1) {
		pdsloc_on = v[0];
	} else if (msg == 0x31 && v != NULL && l >= 1) {
		pdsloc_auto = v[0];
	} else {
		return;
	}
	LOG("t=%u ms: pds: GPS service %u, auto tracking %u", g_ms, pdsloc_on, pdsloc_auto);
}

/* days since 1970-01-01 -> civil date (Howard Hinnant's algorithm) */
static void
pdsloc_civil(int64_t z, uint32_t *y, uint32_t *m, uint32_t *d)
{
	z += 719468;
	int64_t era = (z >= 0 ? z : z - 146096) / 146097;
	uint32_t doe = (uint32_t)(z - era * 146097);
	uint32_t yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
	uint32_t doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
	uint32_t mp = (5 * doy + 2) / 153;
	*d = doy - (153 * mp + 2) / 5 + 1;
	*m = mp < 10 ? mp + 3 : mp - 9;
	*y = (uint32_t)(yoe + era * 400) + (*m <= 2);
}

static void
pdsloc_fix(const uint8_t *d, uint32_t len)
{
	uint16_t l = 0;
	const uint8_t *v;
	uint32_t st = 1;
	if (pdsloc_chan == 0xff || !pdsloc_run) {
		return;
	}
	if ((v = loc_tlv(d, len, 0x02, &l)) != NULL && l >= 1 && v[0] != 2) {
		return;                                         /* the probe's session */
	}
	if ((v = loc_tlv(d, len, 0x01, &l)) != NULL && l >= 4) {
		memcpy(&st, v, 4);
	}
	if (pdsloc_sendfix == 2) {
		pdsloc_sendfix = 1;
		PE_parse_boot_argn("lv_pds_fix", &pdsloc_sendfix, sizeof(pdsloc_sendfix));
	}
	uint8_t s[7 + 4 + 3 + 105];
	uint16_t n = 7, body;
	s[n++] = 0x12; s[n++] = 1; s[n++] = 0; s[n++] = st == 0 ? 0 : 1;         /* session status */
	if (st == 0 && pdsloc_sendfix != 0) {
		uint32_t valid = 0;
		s[n++] = 0x13; s[n++] = 105; s[n++] = 0;
		uint8_t *f = s + n;
		memset(f, 0, 105);
		uint64_t utc = 0;
		if ((v = loc_tlv(d, len, 0x25, &l)) != NULL && l >= 8) {
			memcpy(&utc, v, 8);
			int64_t secs = (int64_t)(utc / 1000);
			uint32_t y, mo, dd, sod = (uint32_t)(secs % 86400);
			int64_t days = secs / 86400;
			pdsloc_civil(days, &y, &mo, &dd);
			uint16_t y16 = (uint16_t)y, ms16 = (uint16_t)(utc % 1000);
			memcpy(f + 4, &y16, 2);
			f[6] = (uint8_t)mo;
			f[7] = (uint8_t)((days + 4) % 7);             /* 1970-01-01 was a Thursday, 0 = Sunday */
			f[8] = (uint8_t)dd;
			f[9] = (uint8_t)(sod / 3600);
			f[10] = (uint8_t)(sod / 60 % 60);
			f[11] = (uint8_t)(sod % 60);
			memcpy(f + 12, &ms16, 2);
			memcpy(f + 15, &utc, 8);
			valid |= 0x1 | 0x2;
		}
		if ((v = loc_tlv(d, len, 0x26, &l)) != NULL && l >= 1) {
			f[14] = v[0];
			valid |= 0x4;
		}
		if ((v = loc_tlv(d, len, 0x28, &l)) != NULL && l >= 4) {
			uint32_t b, tu;
			memcpy(&b, v, 4);
			tu = (uint32_t)loc_fx(b, false, 1);
			memcpy(f + 23, &tu, 4);
			valid |= 0x8;
		}
		static const struct { uint8_t tlv, len, off; uint32_t bit; } map[] = {
			{ 0x10, 8, 27, 0x10 },      /* latitude */
			{ 0x11, 8, 35, 0x20 },      /* longitude */
			{ 0x1a, 4, 43, 0x40 },      /* altitude WGS84 */
			{ 0x1b, 4, 47, 0x80 },      /* altitude MSL */
			{ 0x18, 4, 51, 0x100 },     /* horizontal speed */
			{ 0x1f, 4, 55, 0x200 },     /* vertical speed */
			{ 0x20, 4, 59, 0x400 },     /* heading */
			{ 0x12, 4, 63, 0x800 },     /* horizontal uncertainty circular */
			{ 0x14, 4, 67, 0x1000 },    /* semi-major */
			{ 0x13, 4, 71, 0x2000 },    /* semi-minor */
			{ 0x15, 4, 75, 0x4000 },    /* azimuth */
			{ 0x1c, 4, 79, 0x8000 },    /* vertical uncertainty */
			{ 0x19, 4, 83, 0x10000 },   /* horizontal speed uncertainty */
			{ 0x16, 1, 91, 0x40000 },   /* horizontal confidence */
			{ 0x24, 12, 92, 0x380000 }, /* PDOP, HDOP, VDOP */
		};
		for (unsigned i = 0; i < sizeof(map) / sizeof(map[0]); i++) {
			if ((v = loc_tlv(d, len, map[i].tlv, &l)) != NULL && l >= map[i].len) {
				memcpy(f + map[i].off, v, map[i].len);
				valid |= map[i].bit;
			}
		}
		memcpy(f, &valid, 4);
		n += 105;
		pdsloc_fixes++;
	}
	body = (uint16_t)(n - 7);
	uint16_t txn = 0, msg = 0x01;
	s[0] = 4;                                           /* indication */
	memcpy(s + 1, &txn, 2);
	memcpy(s + 3, &msg, 2);
	memcpy(s + 5, &body, 2);
	qmux_deliver(pdsloc_chan, 0x06, pdsloc_cid, s, n);
	if (pdsloc_reports++ < 5 || pdsloc_reports % 60 == 0) {
		LOG("t=%u ms: pds: report %u to locationd: status %u, %u fixes so far", g_ms, pdsloc_reports, st, pdsloc_fixes);
	}
}

static void
pdsloc_poll(void)
{
	bool want = pdsloc_on && pdsloc_auto;
	if (loc_node == ~0u || want == (pdsloc_run != 0)) {
		return;
	}
	uint8_t t[32];
	uint16_t n = 0;
	if (want) {
		uint64_t mask = 0x181;                          /* position, engine state, fix session state */
		t[n++] = 0x01; t[n++] = 8; t[n++] = 0; memcpy(t + n, &mask, 8); n += 8;
		loc_req_on(PORT_LOCPDS, 0x21, t, n);
		n = 0;
		uint32_t rec = 1, acc = 3, inter = 1, ms = 1000;
		t[n++] = 0x01; t[n++] = 1; t[n++] = 0; t[n++] = 2;                  /* session 2 */
		t[n++] = 0x10; t[n++] = 4; t[n++] = 0; memcpy(t + n, &rec, 4); n += 4;
		t[n++] = 0x11; t[n++] = 4; t[n++] = 0; memcpy(t + n, &acc, 4); n += 4;
		t[n++] = 0x12; t[n++] = 4; t[n++] = 0; memcpy(t + n, &inter, 4); n += 4;
		t[n++] = 0x13; t[n++] = 4; t[n++] = 0; memcpy(t + n, &ms, 4); n += 4;
		loc_req_on(PORT_LOCPDS, 0x22, t, n);
	} else {
		uint8_t s2[4] = { 0x01, 1, 0, 2 };
		loc_req_on(PORT_LOCPDS, 0x23, s2, 4);
	}
	pdsloc_run = want;
	LOG("t=%u ms: pds: LOC session %s for locationd", g_ms, want ? "started" : "stopped");
}

static void
loc_poll(void)
{
	pdsloc_poll();''')

patch(tm, '''	switch (msg) {
	case 0x24: {                                        /* position report */
		uint32_t st = 0;''', '''	switch (msg) {
	case 0x24: {                                        /* position report */
		pdsloc_fix(d, len);
		uint32_t st = 0;''')

# the probe's per-port path also takes the bridge's port
patch(tm, '''	if (dst_port == PORT_LOCP) {                    /* lavender (mk_locprobe.py) */''',
      '''	if (dst_port == PORT_LOCP || dst_port == PORT_LOCPDS) {   /* lavender (mk_locprobe.py, mk_pdsloc.py) */''')

# PDS requests feed the bridge's tracking state
patch(tm, '''	if (msg == 0x36) {                              /* GET_GPS_SERVICE_VERSION: TLV 1 = major, minor (u8) */''',
      '''	pdsloc_req(chan, cid, msg, sdu, len);            /* lavender (mk_pdsloc.py) */
	if (msg == 0x36) {                              /* GET_GPS_SERVICE_VERSION: TLV 1 = major, minor (u8) */''')
print('ok')
