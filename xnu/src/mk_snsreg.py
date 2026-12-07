"""lavender: sensors registry QMI service on the apps node (patch 1290).

On SDM660 the sensors (SSC v1) run in the ADSP and talk QMI over QRTR. Android's sensors.qti hosts the registry
service SNS_REG2_SVC (service 0x10f, IDL major 2) on the apps processor; the ADSP SSC reads its configuration from
it before the sensor manager (SMGR, service 0x100) comes up. Without it the ADSP announces DIAG/TIME/OEM/SYNC
services but never 0x100.

This step announces 0x10f on the ADSP QRTR link, logs every request (message id and TLVs) and answers:
  0x01 VERSION     -> success, interface version, max message id 6
  all others       -> failure (result 1, error 5) so the SSC falls back to its built-in defaults

IDL (libsensor1.so, SNS_REG2_SVC_qmi_idl_service_object_v02): messages 0..6; common resp TLV 0x02 is {u8 result,
u8 error}; SINGLE_READ 0x02 (req 0x01 item u16), SINGLE_WRITE 0x03, GROUP_READ 0x04 (req 0x01 group u16, resp
0x03 group u16 + 0x04 u16 len + data[256]), GROUP_WRITE 0x05.

boot-arg lv_sns_reg: 1 = default (announce + answer), 0 = off.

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
{''', '''static uint32_t sr_on = 1, sr_reqs;
static bool sr_announced;

/* lavender (mk_snsreg.py): sensors registry for the ADSP SSC; logs the requests, answers VERSION, fails the rest */
static void
snsreg_rx(uint32_t node, uint32_t port, uint16_t txn, uint16_t msg, const uint8_t *d, uint32_t len)
{
	uint8_t m[64];
	char tl[96];
	uint32_t n = 7, o = 7, tn = 0;
	uint8_t r[2] = { 0, 0 };

	tl[0] = 0;
	while (o + 3 <= len && tn < sizeof(tl) - 24) {
		uint16_t l = *(const uint16_t *)(d + o + 1);
		uint32_t v = 0;
		if (o + 3 + l > len) {
			break;
		}
		memcpy(&v, d + o + 3, MIN((uint32_t)l, 4u));
		tn += (uint32_t)snprintf(tl + tn, sizeof(tl) - tn, " t%x/%u=%x", d[o], l, v);
		o += 3 + l;
	}
	sr_reqs++;
	if (sr_reqs <= 200) {
		LOG("t=%u.%03u sns_reg: req #%u msg %x txn %x len %u%s", T, sr_reqs, msg, txn, len, tl);
	}
	m[0] = QMI_RESP;
	*(uint16_t *)(m + 1) = txn;
	*(uint16_t *)(m + 3) = msg;
	if (msg == 0x01) {                          /* VERSION */
		uint32_t ver = 1;
		uint16_t maxid = 6;
		n = qm_tlv(m, n, 2, r, 2);
		n = qm_tlv(m, n, 0x10, &ver, 4);
		n = qm_tlv(m, n, 0x11, &maxid, 2);
	} else {
		r[0] = 1;                               /* SNS_RESULT_FAILURE */
		r[1] = 5;                               /* SNS_ERR_FAILED */
		n = qm_tlv(m, n, 2, r, 2);
	}
	*(uint16_t *)(m + 5) = (uint16_t)(n - 7);
	qrtr_send(QRTR_TYPE_DATA, PORT_SNSREG, node, port, m, n);
}

static void
qrtr_rx(const uint8_t *p, uint32_t len)
{''')

sub('''			send_ctrl(QRTR_TYPE_NEW_SERVER, src_node, src_port, SVC_PDM, 0x101, QRTR_NODE_APPS, PORT_PDM);
		}
		send_ctrl(QRTR_TYPE_NEW_SERVER, src_node, src_port, 0, 0, 0, 0);''', '''			send_ctrl(QRTR_TYPE_NEW_SERVER, src_node, src_port, SVC_PDM, 0x101, QRTR_NODE_APPS, PORT_PDM);
		}
		if (sr_on != 0 && (c.a == 0 || c.a == SVC_SNSREG)) {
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
		sr_announced = true;
		(void)PE_parse_boot_argn("lv_sns_reg", &sr_on, sizeof(sr_on));
		if (sr_on != 0) {
			send_ctrl(QRTR_TYPE_NEW_SERVER, q_node, QRTR_PORT_CTRL, SVC_SNSREG, 2, QRTR_NODE_APPS, PORT_SNSREG);
			LOG("t=%u.%03u announced sensors registry 0x10f (lv_sns_reg)", T);
		}
	}''')

open(path, 'w', newline='\n').write(s)
print('ok')
