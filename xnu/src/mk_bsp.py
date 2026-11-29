"""lavender: the kernel answers Apple's BSP QMI service (0xe2) for the baseband's activation (patch 1199, lv_bsp).

Registration works but CommCenter keeps it emergency-only (status bar SOS): "Initial activation state is:
Activated" (the device is), then "Reached steady state, querying activation status from BB" and "baseband
activation status: false". The baseband answers that, over Apple's own QMI service BSP (Baseband Service
Protocol, type 0xe2), which the Qualcomm modem does not have: GET_CLIENT_ID for 0xe2 was refused.
Static analysis (libBasebandCommandDriversQMI, CommCenter): empty requests, 25 s timeout each,
  0xb004 GetManifestStatus -> result TLV 2 + u16 statuses in TLVs 0x01 0x10 0x11 0x13 (1 = activated)
  0xe014 GetBasebandStatus -> result TLV 2 + u16 status in TLV 0x01
  0xb005 GetManifest       -> the manifest bytes (not answered with data: no ticket is made up)
There is no QMI message that pushes a ticket to the baseband. An Apple baseband keeps its activation
locally; here the kernel plays that part of the baseband (as it plays its boot stages, xnu 1063). Nothing
is sent to or pretends to come from Apple's servers.

lv_bsp=1: the kernel grants BSP clients and answers 0xb004 / 0xe014 with lv_bsp_status (default 1) and
lv_bsp_bb (default 1); every other BSP message is logged (first lv_bsp_log=64) and answered "not supported"
(QMI error 0x5e) so nothing waits 25 s. Default 0 until tested.

usage: python mk_bsp.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


tm = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
# the emulated service: helpers after qmux_ctl_reply
patch(tm, '''static void
qmux_ctl(unsigned chan, const uint8_t *sdu, uint32_t len)
{''', '''/*
 * lavender (mk_bsp.py): Apple's BSP service (0xe2) played by the kernel, boot-arg lv_bsp=1. A client of it
 * has node QMUX_EMU (no modem port); its requests go to bsp_request() instead of the modem.
 */
#define QMUX_EMU            0xFFFFFFFFu
#define QMI_SVC_BSP         0xe2
static uint32_t lv_bsp = 2, lv_bsp_status = 1, lv_bsp_bb = 1, lv_bsp_log = 64;

static bool
bsp_on(void)
{
	if (lv_bsp == 2) {
		lv_bsp = 0;
		PE_parse_boot_argn("lv_bsp", &lv_bsp, sizeof(lv_bsp));
		PE_parse_boot_argn("lv_bsp_status", &lv_bsp_status, sizeof(lv_bsp_status));
		PE_parse_boot_argn("lv_bsp_bb", &lv_bsp_bb, sizeof(lv_bsp_bb));
		PE_parse_boot_argn("lv_bsp_log", &lv_bsp_log, sizeof(lv_bsp_log));
	}
	return lv_bsp != 0;
}

/* a service response: {flags 2, txn u16, msg u16, len u16}, result TLV 2, then `tlvs` as they are */
static void
bsp_reply(unsigned chan, uint8_t cid, uint16_t txn, uint16_t msg, uint16_t err, const uint8_t *tlvs, uint16_t tlen)
{
	uint8_t s[7 + 7 + 64];
	uint16_t n = 0, body = (uint16_t)(7 + tlen);
	if (tlen > 64) {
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
	memcpy(s + n, tlvs, tlen); n += tlen;
	qmux_deliver(chan, QMI_SVC_BSP, cid, s, n);
}

static uint8_t *
bsp_u16(uint8_t *p, uint8_t type, uint16_t v)
{
	p[0] = type; p[1] = 2; p[2] = 0;
	memcpy(p + 3, &v, 2);
	return p + 5;
}

static void
bsp_request(unsigned chan, uint8_t cid, const uint8_t *sdu, uint32_t len)
{
	static uint32_t logged;
	if (len < 7 || sdu[0] != 0) {
		return;
	}
	uint16_t txn, msg;
	memcpy(&txn, sdu + 1, 2);
	memcpy(&msg, sdu + 3, 2);
	uint8_t t[64], *p = t;
	switch (msg) {
	case 0xb004:                                    /* GetManifestStatus: root, activation, provisioning, overall */
		p = bsp_u16(p, 0x01, (uint16_t)lv_bsp_status);
		p = bsp_u16(p, 0x10, (uint16_t)lv_bsp_status);
		p = bsp_u16(p, 0x11, (uint16_t)lv_bsp_status);
		p = bsp_u16(p, 0x13, (uint16_t)lv_bsp_status);
		bsp_reply(chan, cid, txn, msg, 0, t, (uint16_t)(p - t));
		break;
	case 0xe014:                                    /* GetBasebandStatus */
		p = bsp_u16(p, 0x01, (uint16_t)lv_bsp_bb);
		bsp_reply(chan, cid, txn, msg, 0, t, (uint16_t)(p - t));
		break;
	default:
		bsp_reply(chan, cid, txn, msg, 0x5e, NULL, 0);  /* QMI_ERR_NOT_SUPPORTED */
		break;
	}
	if (logged++ < lv_bsp_log) {
		LOG("qmux%u: BSP request %#x (%u bytes) -> %s", chan + 1, msg, len,
		    msg == 0xb004 || msg == 0xe014 ? "answered" : "not supported");
	}
}

static void
qmux_ctl(unsigned chan, const uint8_t *sdu, uint32_t len)
{''')
# GET_VERSION_INFO: list BSP too
patch(tm, '''		v[0] = count;
		qmux_ctl_reply(chan, txn, msg, 0, 1, v, (uint16_t)(1 + 5 * count));''', '''		if (bsp_on() && count < 64) {               /* lavender (mk_bsp.py) */
			uint16_t major = 1, minor = 0;
			v[1 + 5 * count] = QMI_SVC_BSP;
			memcpy(v + 2 + 5 * count, &major, 2);
			memcpy(v + 4 + 5 * count, &minor, 2);
			count++;
		}
		v[0] = count;
		qmux_ctl_reply(chan, txn, msg, 0, 1, v, (uint16_t)(1 + 5 * count));''')
# GET_CLIENT_ID: grant BSP without a modem service
patch(tm, '''		if (srv < 0 || slot < 0 || svc == 0) {
			LOG("qmux%u: client id for service %#x refused (%s)"''', '''		if (svc == QMI_SVC_BSP && srv < 0 && slot >= 0 && bsp_on()) {   /* lavender (mk_bsp.py) */
			qmux_cl[slot].used = true;
			qmux_cl[slot].chan = (uint8_t)chan;
			qmux_cl[slot].svc = svc;
			qmux_cl[slot].cid = cid;
			qmux_cl[slot].node = QMUX_EMU;
			qmux_cl[slot].port = 0;
			out[0] = svc;
			out[1] = cid;
			LOG("qmux%u: service %#x (BSP) client %u = played by the kernel", chan + 1, svc, cid);
			qmux_ctl_reply(chan, txn, msg, 0, 1, out, 2);
			break;
		}
		if (srv < 0 || slot < 0 || svc == 0) {
			LOG("qmux%u: client id for service %#x refused (%s)"''')
# RELEASE_CLIENT_ID: no modem client to delete for an emulated one
patch(tm, '''			if (qmux_cl[i].used && qmux_cl[i].chan == chan && qmux_cl[i].svc == t1[0] && qmux_cl[i].cid == t1[1]) {
				struct qrtr_ctrl c = { QRTR_TYPE_DEL_CLIENT, QRTR_NODE_APPS, PORT_QMUX + i, 0, 0 };
				qrtr_send(QRTR_TYPE_DEL_CLIENT, QRTR_PORT_CTRL, q_modem_node, QRTR_PORT_CTRL, &c, sizeof(c));
				qmux_cl[i].used = false;''', '''			if (qmux_cl[i].used && qmux_cl[i].chan == chan && qmux_cl[i].svc == t1[0] && qmux_cl[i].cid == t1[1]) {
				if (qmux_cl[i].node != QMUX_EMU) {      /* lavender (mk_bsp.py) */
					struct qrtr_ctrl c = { QRTR_TYPE_DEL_CLIENT, QRTR_NODE_APPS, PORT_QMUX + i, 0, 0 };
					qrtr_send(QRTR_TYPE_DEL_CLIENT, QRTR_PORT_CTRL, q_modem_node, QRTR_PORT_CTRL, &c, sizeof(c));
				}
				qmux_cl[i].used = false;''')
# requests of an emulated client
patch(tm, '''					if (qmux_cl[i].used && qmux_cl[i].chan == chan && qmux_cl[i].svc == svc && qmux_cl[i].cid == cid) {
						qrtr_send(QRTR_TYPE_DATA, PORT_QMUX + i, qmux_cl[i].node, qmux_cl[i].port, sdu, slen);''', '''					if (qmux_cl[i].used && qmux_cl[i].chan == chan && qmux_cl[i].svc == svc && qmux_cl[i].cid == cid) {
						if (qmux_cl[i].node == QMUX_EMU) {      /* lavender (mk_bsp.py) */
							bsp_request(chan, cid, sdu, slen);
							sent = true;
							break;
						}
						qrtr_send(QRTR_TYPE_DATA, PORT_QMUX + i, qmux_cl[i].node, qmux_cl[i].port, sdu, slen);''')
print('ok')
