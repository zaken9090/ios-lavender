"""lavender: the kernel plays QMI PDS (service 0x06) for locationd's GNSS, step 1: discovery (patch 1293, lv_pds).

On the iPhone X with a Qualcomm baseband (D22, iPhone10,3) the GNSS receiver is the modem's: locationd's
CLEurekaController talks QMI PDS (Position Determination Service, type 0x06) through CommCenter's QMI proxy -
position event reports, Apple's own consolidated NMEA, measurements, time transfer. This phone's modem (SDM660
MPSS) has no PDS any more, only its successor LOC (0x10, port 0x52): GET_CLIENT_ID for 0x06 was refused and
locationd stayed without a GNSS device.

Step 1 (this patch): with lv_pds=1 the bridge grants PDS clients as an emulated service (like BSP, mk_bsp.py),
lists PDS 1.x in GET_VERSION_INFO, logs every PDS request (message id, size, first TLV bytes; first lv_pds_log=200)
and answers each with plain success (or lv_pds_err=E for message lv_pds_errmsg, 0xffff = all), so the order and content of locationd's requests can be read. Step 2 will
answer them from QMI LOC on the modem. Default 0 until it answers for real.

usage: python mk_pdsemu.py XNU_TREE   (after mk_bsp.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


tm = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
patch(tm, '''static void
qmux_ctl(unsigned chan, const uint8_t *sdu, uint32_t len)
{''', '''/* lavender (mk_pdsemu.py): QMI PDS (0x06) played by the kernel for locationd, lv_pds=1; step 1 logs and acks */
#define QMI_SVC_PDS         0x06
static uint32_t lv_pds = 2, lv_pds_log = 200, lv_pds_err = 0, lv_pds_errmsg = 0xffff;   /* error for errmsg (0xffff all) */

static bool
pds_on(void)
{
	if (lv_pds == 2) {
		lv_pds = 0;
		PE_parse_boot_argn("lv_pds", &lv_pds, sizeof(lv_pds));
		PE_parse_boot_argn("lv_pds_log", &lv_pds_log, sizeof(lv_pds_log));
		PE_parse_boot_argn("lv_pds_err", &lv_pds_err, sizeof(lv_pds_err));
		PE_parse_boot_argn("lv_pds_errmsg", &lv_pds_errmsg, sizeof(lv_pds_errmsg));
	}
	return lv_pds != 0;
}

static void
pds_reply(unsigned chan, uint8_t cid, uint16_t txn, uint16_t msg, uint16_t err, const uint8_t *tlvs, uint16_t tlen)
{
	uint8_t s[7 + 7 + 256];
	uint16_t n = 0, body = (uint16_t)(7 + tlen);
	if (tlen > 256) {
		return;
	}
	s[n++] = 2;                                     /* response */
	memcpy(s + n, &txn, 2); n += 2;
	memcpy(s + n, &msg, 2); n += 2;
	memcpy(s + n, &body, 2); n += 2;
	s[n++] = 2; s[n++] = 4; s[n++] = 0;
	uint16_t res = err != 0 ? 1 : 0;
	memcpy(s + n, &res, 2); n += 2;
	memcpy(s + n, &err, 2); n += 2;
	if (tlen != 0) {
		memcpy(s + n, tlvs, tlen); n += tlen;
	}
	qmux_deliver(chan, QMI_SVC_PDS, cid, s, n);
}

static void
pds_request(unsigned chan, uint8_t cid, const uint8_t *sdu, uint32_t len)
{
	static uint32_t logged;
	if (len < 7 || sdu[0] != 0) {
		return;
	}
	uint16_t txn, msg, body;
	memcpy(&txn, sdu + 1, 2);
	memcpy(&msg, sdu + 3, 2);
	memcpy(&body, sdu + 5, 2);
	if (logged++ < lv_pds_log) {
		char hex[2 * 48 + 1];
		uint32_t k = 0;
		for (uint32_t i = 7; i < len && k < 48; i++, k++) {
			snprintf(hex + 2 * k, 3, "%02x", sdu[i]);
		}
		hex[2 * k] = 0;
		LOG("t=%u ms: qmux%u: PDS request %#x txn %u (%u B TLVs): %s", g_ms, chan + 1, msg, txn, body, hex);
	}
	static uint8_t gps_on;                          /* QMI_PDS_SET_GPS_SERVICE_STATE (0x21) TLV 0x01 */
	static uint64_t gps_mask;                       /* and its TLV 0x10 */
	uint8_t t[16];
	uint16_t tn = 0;
	for (uint32_t o = 7; o + 3 <= len; ) {          /* request TLVs */
		uint16_t tl;
		memcpy(&tl, sdu + o + 1, 2);
		if (o + 3 + tl > len) {
			break;
		}
		if (msg == 0x21 && sdu[o] == 0x01 && tl >= 1) {
			gps_on = sdu[o + 3];
		}
		if (msg == 0x21 && sdu[o] == 0x10 && tl >= 8) {
			memcpy(&gps_mask, sdu + o + 3, 8);
		}
		o += 3 + tl;
	}
	if (msg == 0x36) {                              /* GET_GPS_SERVICE_VERSION: TLV 1 = major, minor (u8) */
		t[0] = 0x01; t[1] = 2; t[2] = 0; t[3] = 1; t[4] = 0;
		tn = 5;
	} else if (msg == 0x20) {                       /* GET_GPS_SERVICE_STATE: TLV 1 = on, tracking state; 0x10 = mask */
		t[0] = 0x01; t[1] = 2; t[2] = 0; t[3] = gps_on; t[4] = 1;   /* tracking 1 = inactive */
		t[5] = 0x10; t[6] = 8; t[7] = 0; memcpy(t + 8, &gps_mask, 8);
		tn = 16;
	}
	pds_reply(chan, cid, txn, msg, lv_pds_errmsg == 0xffff || lv_pds_errmsg == msg ? (uint16_t)lv_pds_err : 0, tn != 0 ? t : NULL, tn);
}

static void
qmux_ctl(unsigned chan, const uint8_t *sdu, uint32_t len)
{''')
patch(tm, '''		if (bsp_on() && count < 64) {               /* lavender (mk_bsp.py) */''', '''		if (pds_on() && count < 64) {               /* lavender (mk_pdsemu.py) */
			uint16_t major = 1, minor = 0;
			v[1 + 5 * count] = QMI_SVC_PDS;
			memcpy(v + 2 + 5 * count, &major, 2);
			memcpy(v + 4 + 5 * count, &minor, 2);
			count++;
		}
		if (bsp_on() && count < 64) {               /* lavender (mk_bsp.py) */''')
patch(tm, '''		if (svc == QMI_SVC_BSP && srv < 0 && slot >= 0 && bsp_on()) {   /* lavender (mk_bsp.py) */''', '''		if (svc == QMI_SVC_PDS && srv < 0 && slot >= 0 && pds_on()) {   /* lavender (mk_pdsemu.py) */
			qmux_cl[slot].used = true;
			qmux_cl[slot].chan = (uint8_t)chan;
			qmux_cl[slot].svc = svc;
			qmux_cl[slot].cid = cid;
			qmux_cl[slot].node = QMUX_EMU;
			qmux_cl[slot].port = 0;
			out[0] = svc;
			out[1] = cid;
			LOG("t=%u ms: qmux%u: service %#x (PDS) client %u = played by the kernel", g_ms, chan + 1, svc, cid);
			qmux_ctl_reply(chan, txn, msg, 0, 1, out, 2);
			break;
		}
		if (svc == QMI_SVC_BSP && srv < 0 && slot >= 0 && bsp_on()) {   /* lavender (mk_bsp.py) */''')
patch(tm, '''						if (qmux_cl[i].node == QMUX_EMU) {      /* lavender (mk_bsp.py) */
							bsp_request(chan, cid, sdu, slen);''', '''						if (qmux_cl[i].node == QMUX_EMU) {      /* lavender (mk_bsp.py, mk_pdsemu.py) */
							if (svc == QMI_SVC_PDS) {
								pds_request(chan, cid, sdu, slen);
							} else {
								bsp_request(chan, cid, sdu, slen);
							}''')
print('ok')
