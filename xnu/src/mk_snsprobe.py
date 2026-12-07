"""lavender: ask the ADSP sensor manager which sensors it found (patch 1291, after mk_snsreg.py).

With the registry (1290) the ADSP SSC brings up SMGR (QMI service 0x100, IDL v1). As soon as it is announced the
kernel sends, from its own client port 0x4003:
  0x05 ALL_SENSOR_INFO (empty)  -> 0x03 { u8 n, n x { u8 SensorID, u8 len, char ShortName[len] } }
  0x06 SINGLE_SENSOR_INFO (0x01 u8 SensorID) for every sensor -> logged as hex for offline decoding
  0x02 REPORT add, 5 Hz, all sensors -> 0x03 REPORT_IND logged every 10th (Q16 x1000); deleted after 150
Found on lavender: ACCEL 0 + GYRO 10 (ICM20607), MAG 20 (AK09918), PROX_LIGHT 40 (stk3x3x).
IDL: libsensor1.so SNS_SMGR_SVC_qmi_idl_service_object_v01 (resp 0x05 max 369 B, 0x06 max 1049 B).

boot-arg lv_sns_probe: 1 = default, 0 = off.

usage: python mk_snsprobe.py XNU_TREE   (after mk_snsreg.py)
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazAudio.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''#define PORT_SNSREG         0x4002
''', '''#define PORT_SNSREG         0x4002
#define SVC_SMGR            0x100               /* lavender (mk_snsprobe.py): SNS_SMGR_SVC, IDL v1 */
#define PORT_SMGRC          0x4003              /* our client port */
''')

sub('''static void
qrtr_rx(const uint8_t *p, uint32_t len)
{''', '''/* ---- lavender (mk_snsprobe.py): which sensors did SMGR find */
static uint32_t sp_on = 1, sp_node, sp_port;
static uint16_t sp_txn;
static bool sp_asked;
static uint8_t sp_ids[4], sp_n;
static uint32_t sp_inds;
static void smgr_report(uint8_t action);

static void
smgr_req(uint16_t msg, const uint8_t *tlvs, uint32_t tlen)
{
	uint8_t m[300];

	if (tlen > sizeof(m) - 7) {
		return;
	}
	m[0] = QMI_REQ;
	*(uint16_t *)(m + 1) = ++sp_txn;
	*(uint16_t *)(m + 3) = msg;
	*(uint16_t *)(m + 5) = (uint16_t)tlen;
	if (tlen != 0) {
		memcpy(m + 7, tlvs, tlen);
	}
	qrtr_send(QRTR_TYPE_DATA, PORT_SMGRC, sp_node, sp_port, m, 7 + tlen);
}

static void
smgr_hex(const char *what, const uint8_t *d, uint32_t len)
{
	char line[3 * 48 + 1];

	for (uint32_t o = 0; o < len && o < 1100; o += 48) {
		uint32_t k = 0;
		for (uint32_t i = o; i < len && i < o + 48; i++) {
			k += (uint32_t)snprintf(line + k, sizeof(line) - k, "%02x", d[i]);
		}
		LOG("t=%u.%03u smgr %s +%03x: %s", T, what, o, line);
	}
}

/* REPORT (0x02): 0x01 ReportId u8, 0x02 Action u8 (1 add, 2 delete), 0x03 ReportRate u16 Hz, 0x04 BufferFactor u8,
 * 0x05 { u8 n, n x 19-byte item (sns_smgr_common type 0) { SensorId, DataType, Sensitivity, Decimation
 * (2 = recent sample), u16 MinSampleRate, 5 x u8 (stationary/threshold options), s32 ThresholdMinMax[2] } };
 * all primary data types plus the secondary of PROX_LIGHT (light) */
static void
smgr_report(uint8_t action)
{
	uint8_t q[200];
	uint32_t n = 0, cnt = 0, ip;
	uint8_t one = 1, zero = 0;
	uint16_t rate = action == 1 ? 5 : 0;

	n = qm_tlv(q, n, 1, &one, 1);
	n = qm_tlv(q, n, 2, &action, 1);
	n = qm_tlv(q, n, 3, &rate, 2);
	n = qm_tlv(q, n, 4, &zero, 1);
	q[n] = 5;
	ip = n + 4;
	for (uint32_t i = 0; action == 1 && i < sp_n; i++) {
		for (uint8_t dt = 0; dt < (sp_ids[i] == 40 ? 2 : 1); dt++) {
			uint8_t *it = q + ip + cnt * 19;
			bzero(it, 19);
			it[0] = sp_ids[i];
			it[1] = dt;
			it[3] = 2;                      /* SNS_SMGR_DECIMATION_RECENT_SAMPLE */
			cnt++;
		}
	}
	*(uint16_t *)(q + n + 1) = (uint16_t)(1 + cnt * 19);
	q[n + 3] = (uint8_t)cnt;
	n = ip + cnt * 19;
	smgr_req(0x02, q, n);
	LOG("t=%u.%03u smgr: report 1 %s, %u items at %u Hz", T, action == 1 ? "add" : "delete", cnt, rate);
}

/* REPORT_IND (0x03): 0x01 ReportId, 0x02 status, 0x03 CurrentRate u16, 0x04 { u8 n, 21-byte items (type 2)
 * { SensorId, DataType, s32 Data[3] (Q16), u32 TimeStamp, Flags, ItemQuality, u8 } } */
static void
smgr_ind(const uint8_t *d, uint32_t len)
{
	uint16_t msg = *(const uint16_t *)(d + 3), l = 0;
	const uint8_t *v = qm_find(d, len, 4, &l);

	sp_inds++;
	if (sp_inds <= 2) {
		smgr_hex("ind", d, len);
	}
	if (msg == 0x03 && v != NULL && l >= 1 && v[0] != 0 && (sp_inds % 10) == 1) {
		uint32_t isz = (uint32_t)(l - 1) / v[0];
		for (uint32_t i = 0; i < v[0] && isz >= 14; i++) {
			const uint8_t *it = v + 1 + i * isz;
			int32_t x, y, z;
			memcpy(&x, it + 2, 4);
			memcpy(&y, it + 6, 4);
			memcpy(&z, it + 10, 4);
			LOG("t=%u.%03u smgr: ind %u sensor %u/%u: %d %d %d (x1000)", T, sp_inds, it[0], it[1],
			    (int)(((int64_t)x * 1000) >> 16), (int)(((int64_t)y * 1000) >> 16), (int)(((int64_t)z * 1000) >> 16));
		}
	}
	if (sp_inds == 150) {                       /* about 30 s at 5 Hz, then stop the sensors again */
		smgr_report(2);
	}
}

static void
smgr_rx(const uint8_t *d, uint32_t len)
{
	uint16_t msg = *(const uint16_t *)(d + 3), l = 0;
	const uint8_t *r = qm_find(d, len, 2, &l);
	const uint8_t *v;

	LOG("t=%u.%03u smgr: resp msg %x, %u B, result %u err %u", T, msg, len, r && l >= 2 ? r[0] : 0xff,
	    r && l >= 2 ? r[1] : 0xff);
	if (msg == 0x05 && (v = qm_find(d, len, 3, &l)) != NULL && l >= 1) {
		uint32_t o = 1;
		for (uint32_t i = 0; i < v[0] && o + 2 <= l; i++) {
			char name[20];
			uint8_t id = v[o], nl = v[o + 1];
			if (o + 2 + nl > l) {
				break;
			}
			memcpy(name, v + o + 2, MIN((uint32_t)nl, sizeof(name) - 1));
			name[MIN((uint32_t)nl, sizeof(name) - 1)] = 0;
			LOG("t=%u.%03u smgr: sensor %u \\"%s\\"", T, id, name);
			uint8_t q[4] = { 1, 1, 0, id };
			smgr_req(0x06, q, 4);
			if (sp_n < 4) {
				sp_ids[sp_n++] = id;
			}
			o += 2 + nl;
		}
		smgr_report(1);
	} else if (msg == 0x02) {
		smgr_hex("report", d, len);
	} else {
		smgr_hex(msg == 0x06 ? "info" : "resp", d, len);
	}
}

static void
qrtr_rx(const uint8_t *p, uint32_t len)
{''')

sub('''		q_services++;
		LOG("t=%u.%03u ADSP service %x v%u inst %x node %u port %x", T, c.a, c.b & 0xFF, c.b >> 8, c.c, c.d);''', '''		q_services++;
		LOG("t=%u.%03u ADSP service %x v%u inst %x node %u port %x", T, c.a, c.b & 0xFF, c.b >> 8, c.c, c.d);
		if (c.a == SVC_SMGR && !sp_asked) {     /* lavender: mk_snsprobe.py */
			(void)PE_parse_boot_argn("lv_sns_probe", &sp_on, sizeof(sp_on));
			sp_asked = true;
			if (sp_on != 0) {
				sp_node = c.c;
				sp_port = c.d;
				smgr_req(0x05, NULL, 0);
				LOG("t=%u.%03u smgr: asked for all sensors (lv_sns_probe)", T);
			}
		}''')

sub('''		} else if (dst_port == PORT_SNSREG && size >= 7 && p[hlen] == QMI_REQ) {''', '''		} else if (dst_port == PORT_SMGRC && size >= 7 && p[hlen] == QMI_RESP) {
			smgr_rx(p + hlen, size);
		} else if (dst_port == PORT_SMGRC && size >= 7 && p[hlen] == 4) {     /* QMI indication */
			smgr_ind(p + hlen, size);
		} else if (dst_port == PORT_SNSREG && size >= 7 && p[hlen] == QMI_REQ) {''')

open(path, 'w', newline='\n').write(s)
print('ok')
