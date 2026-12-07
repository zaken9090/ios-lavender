"""lavender: sensors registry QMI service on the apps node (patch 1290).

On SDM660 the sensors (SSC v1) run in the ADSP and talk QMI over QRTR. Android's sensors.qti hosts the registry
service SNS_REG2_SVC (service 0x10f, IDL major 2) on the apps processor; the ADSP SSC reads its configuration from
it (GROUP_READ of the SSI groups 0xce4..0xd01, the SAM/SMGR groups) before the sensor manager (SMGR, service
0x100) comes up. Without it the ADSP announces DIAG/TIME/OEM/SYNC services but never 0x100.

The kernel announces 0x10f on the ADSP QRTR link and serves the registry image sns.reg from the payload's
firmware archive (tools/mksnsreg.py builds it locally from the vendor's sensors.qti layout and
sensor_def_qcomdev.conf; never from persist). Writes go to a RAM copy (not kept across boots).
  0x01 VERSION       -> success, interface version 1, max message id 6
  0x02 SINGLE_READ   req 0x01 item u16           -> 0x03 item u16, 0x04 { u8 len, data[8] }
  0x03 SINGLE_WRITE  req 0x01 item, 0x02 { u8 len, data }
  0x04 GROUP_READ    req 0x01 group u16          -> 0x03 group u16, 0x04 { u16 len, data[256] }
  0x05 GROUP_WRITE   req 0x01 group, 0x02 { u16 len, data }
  others, unknown ids, no sns.reg -> failure (result 1, error 5)
Common resp TLV 0x02 is { u8 result, u8 error } (IDL in libsensor1.so, SNS_REG2_SVC_qmi_idl_service_object_v02).

boot-arg lv_sns_reg: 1 = default (announce + serve), 0 = off.

usage: python mk_snsreg.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazAudio.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''#define PORT_PDM            0x4001
''', '''#define PORT_PDM            0x4001
#define SVC_SNSREG          0x10f               /* lavender (mk_snsreg.py): SNS_REG2_SVC, IDL v2 */
#define PORT_SNSREG         0x4002
''')

sub('''static void
qrtr_rx(const uint8_t *p, uint32_t len)
{''', '''/* ---- lavender (mk_snsreg.py): sensors registry for the ADSP SSC, image sns.reg from tools/mksnsreg.py */
extern "C" const uint8_t *lavender_fw(const char *name, uint32_t *size);

static uint32_t sr_on = 1, sr_reqs, sr_fails, sr_writes;
static bool sr_announced;
static uint8_t *sr_file;                        /* RAM copy of sns.reg */
static uint32_t sr_ng, sr_ni, sr_doff, sr_dsize;

static void
snsreg_load(void)
{
	uint32_t sz = 0, h[4];
	const uint8_t *f = lavender_fw("sns.reg", &sz);

	if (f == NULL || sz < 24 || memcmp(f, "LVSNSREG", 8) != 0) {
		LOG("t=%u.%03u sns_reg: no sns.reg in the firmware archive (tools/mksnsreg.py): all reads fail", T);
		return;
	}
	memcpy(h, f + 8, sizeof(h));
	if (h[2] > sz || h[3] > sz - h[2] || 24 + ((uint64_t)h[0] + h[1]) * 8 > h[2]) {
		LOG("t=%u.%03u sns_reg: sns.reg is malformed (%u B)", T, sz);
		return;
	}
	if ((sr_file = (uint8_t *)IOMalloc(sz)) == NULL) {
		return;
	}
	memcpy(sr_file, f, sz);
	sr_ng = h[0];
	sr_ni = h[1];
	sr_doff = h[2];
	sr_dsize = h[3];
	LOG("t=%u.%03u sns_reg: %u groups, %u items, %u B image", T, sr_ng, sr_ni, sr_dsize);
}

/* group (or item) id -> data pointer and size, NULL if unknown */
static uint8_t *
snsreg_find(bool group, uint16_t id, uint32_t *size)
{
	if (sr_file == NULL) {
		return NULL;
	}
	const uint8_t *t = sr_file + 24 + (group ? 0 : sr_ng * 8);
	for (uint32_t i = 0, n = group ? sr_ng : sr_ni; i < n; i++, t += 8) {
		uint16_t tid, tsz;
		uint32_t off;
		memcpy(&tid, t, 2);
		memcpy(&tsz, t + 2, 2);
		memcpy(&off, t + 4, 4);
		if (tid == id && off <= sr_dsize && tsz <= sr_dsize - off) {
			*size = tsz;
			return sr_file + sr_doff + off;
		}
	}
	return NULL;
}

static void
snsreg_rx(uint32_t node, uint32_t port, uint16_t txn, uint16_t msg, const uint8_t *d, uint32_t len)
{
	uint8_t m[300];
	uint8_t r[2] = { 0, 0 };
	uint16_t id = 0, l = 0;
	uint32_t n = 7, sz = 0;
	const uint8_t *v;
	uint8_t *data = NULL;
	bool ok = false;

	if ((v = qm_find(d, len, 1, &l)) != NULL && l >= 2) {
		memcpy(&id, v, 2);
	}
	m[0] = QMI_RESP;
	*(uint16_t *)(m + 1) = txn;
	*(uint16_t *)(m + 3) = msg;
	switch (msg) {
	case 0x01: {                                /* VERSION */
		uint32_t ver = 1;
		uint16_t maxid = 6;
		n = qm_tlv(m, n, 2, r, 2);
		n = qm_tlv(m, n, 0x10, &ver, 4);
		n = qm_tlv(m, n, 0x11, &maxid, 2);
		ok = true;
		break;
	}
	case 0x02:                                  /* SINGLE_READ */
	case 0x04:                                  /* GROUP_READ */
		data = snsreg_find(msg == 0x04, id, &sz);
		if (data == NULL || sz > (msg == 0x04 ? 256u : 8u)) {
			break;
		}
		n = qm_tlv(m, n, 2, r, 2);
		n = qm_tlv(m, n, 3, &id, 2);
		m[n] = 4;
		if (msg == 0x04) {
			*(uint16_t *)(m + n + 1) = (uint16_t)(2 + sz);
			*(uint16_t *)(m + n + 3) = (uint16_t)sz;
			memcpy(m + n + 5, data, sz);
			n += 5 + sz;
		} else {
			*(uint16_t *)(m + n + 1) = (uint16_t)(1 + sz);
			m[n + 3] = (uint8_t)sz;
			memcpy(m + n + 4, data, sz);
			n += 4 + sz;
		}
		ok = true;
		break;
	case 0x03:                                  /* SINGLE_WRITE */
	case 0x05:                                  /* GROUP_WRITE */
		data = snsreg_find(msg == 0x05, id, &sz);
		if (data == NULL || (v = qm_find(d, len, 2, &l)) == NULL) {
			break;
		}
		if (msg == 0x05 && l >= 2) {
			uint16_t dl;
			memcpy(&dl, v, 2);
			memcpy(data, v + 2, MIN((uint32_t)MIN(dl, (uint16_t)(l - 2)), sz));
		} else if (msg == 0x03 && l >= 1) {
			memcpy(data, v + 1, MIN((uint32_t)MIN(v[0], (uint8_t)(l - 1)), sz));
		}
		sr_writes++;
		n = qm_tlv(m, n, 2, r, 2);
		ok = true;
		break;
	default:
		break;
	}
	if (!ok) {
		r[0] = 1;                               /* SNS_RESULT_FAILURE */
		r[1] = 5;                               /* SNS_ERR_FAILED */
		n = qm_tlv(m, 7, 2, r, 2);
		sr_fails++;
	}
	*(uint16_t *)(m + 5) = (uint16_t)(n - 7);
	qrtr_send(QRTR_TYPE_DATA, PORT_SNSREG, node, port, m, n);
	sr_reqs++;
	if (sr_reqs <= 120 || !ok) {
		LOG("t=%u.%03u sns_reg: #%u msg %x id %x -> %s %u B (fails %u, writes %u)", T, sr_reqs, msg, id,
		    ok ? "ok" : "FAIL", sz, sr_fails, sr_writes);
	}
}

static void
qrtr_rx(const uint8_t *p, uint32_t len)
{''')

sub('''			send_ctrl(QRTR_TYPE_NEW_SERVER, src_node, src_port, SVC_PDM, 0x101, QRTR_NODE_APPS, PORT_PDM);
		}
		send_ctrl(QRTR_TYPE_NEW_SERVER, src_node, src_port, 0, 0, 0, 0);''', '''			send_ctrl(QRTR_TYPE_NEW_SERVER, src_node, src_port, SVC_PDM, 0x101, QRTR_NODE_APPS, PORT_PDM);
		}
		if (sr_on != 0 && sr_announced && (c.a == 0 || c.a == SVC_SNSREG)) {
			send_ctrl(QRTR_TYPE_NEW_SERVER, src_node, src_port, SVC_SNSREG, 2, QRTR_NODE_APPS, PORT_SNSREG);
		}
		send_ctrl(QRTR_TYPE_NEW_SERVER, src_node, src_port, 0, 0, 0, 0);''')

sub('''			pdm_rx(src_node, src_port, *(const uint16_t *)(p + hlen + 1), *(const uint16_t *)(p + hlen + 3), p + hlen, size);
		} else if''', '''			pdm_rx(src_node, src_port, *(const uint16_t *)(p + hlen + 1), *(const uint16_t *)(p + hlen + 3), p + hlen, size);
		} else if (dst_port == PORT_SNSREG && size >= 7 && p[hlen] == QMI_REQ) {
			snsreg_rx(src_node, src_port, *(const uint16_t *)(p + hlen + 1), *(const uint16_t *)(p + hlen + 3), p + hlen, size);
		} else if''')

sub('''		q_announced = true;
		LOG("t=%u.%03u announced pd-mapper 0x40", T);
	}''', '''		q_announced = true;
		LOG("t=%u.%03u announced pd-mapper 0x40", T);
	}
	if (q_hello_rx && !sr_announced) {
		(void)PE_parse_boot_argn("lv_sns_reg", &sr_on, sizeof(sr_on));
		if (sr_on != 0) {
			snsreg_load();
			send_ctrl(QRTR_TYPE_NEW_SERVER, q_node, QRTR_PORT_CTRL, SVC_SNSREG, 2, QRTR_NODE_APPS, PORT_SNSREG);
			LOG("t=%u.%03u announced sensors registry 0x10f (lv_sns_reg)", T);
		}
		sr_announced = true;
	}''')

open(path, 'w', newline='\n').write(s)
print('ok')
