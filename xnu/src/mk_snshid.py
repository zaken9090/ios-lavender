"""lavender: the ADSP sensors as iOS HID services (patch 1292, after mk_snsreg.py and mk_snsprobe.py).

The iOS consumers all use IOHIDEventSystemClient with usage-pair matching (no AppleSPU user client for the data):
  accelerometer  0xff00/3    event 13 (x/y/z in g)            locationd CLAccelerometer, backboardd BKAccelerometer
  gyroscope      0xff00/9    event 20 (x/y/z rad/s)           locationd CLGyro
  compass        0xff00/0xa  event 21 (x/y/z uT)              locationd CLMagnetometer (no Transport=SPU: the SPU
                                                              compass plugins would take it)
  ambient light  0xff00/4    event 12 (level = lux)           CoreBrightness in backboardd (auto-brightness)
  proximity      0xff00/8    event 14 (mask 0x40 = near)      backboardd BKHIDUISensorController; mode property
                                                              ProxDetectionMode (0 = off)
  orientation    0x20/0x8a   event 10, CM usage 100-106       locationd CLOrientationNotifier (interface rotation);
                                                              computed here from the accelerometer
SweetHIDSensors (IOResources personality) publishes them (Transport "LV-SSC", Built-In). ReportInterval (us) is kept
per user client (setClientProperties: locationd and backboardd share the accelerometer and fought over it, run sh2);
a sensor runs at the fastest rate its open clients ask for; a client that set none counts as 0 for the motion
sensors and as the default (light/prox 5 Hz, orientation 10 Hz) for the others; orientation keeps the accelerometer
at >= 10 Hz. TopazAudio (SMGR client from 1291) keeps one BUFFERING report (0x21) per sensor, as the Android HAL
sensors.ssc.so does (a periodic REPORT refused light/prox, and with one active SMGR refuses all BUFFERING),
re-sent from its poll loop when their rates change (lv_sns_want), and hands every sample to lv_sns_sample. Axes: SMGR uses the Android frame (+9.8 m/s2 on z face up); iOS reports -1 g, so
the accelerometer is negated and scaled to g; magnetometer Gauss -> uT (x100).

boot-args: lv_sns_hid=0: no HID services (the 1291 boot list stays); lv_sns_prox=1: proximity runs while open even
with ProxDetectionMode 0; lv_sns_alscal=N: calibration of the light item (0 full = default, 1 factory, 2 raw);
lv_sns_lphz=N: rate of the light and prox reports, 1-15 Hz (default 5); they run from SMGR's start on, since SMGR
takes them only in the client's first burst right behind an accel add (runs pwf0-pwi3).

usage: python mk_snshid.py XNU_TREE   (after mk_snsprobe.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/TopazAudio.cpp', [(
    '''static uint32_t sp_inds;
static void smgr_report(uint8_t action);
''', '''static uint32_t sp_inds;
static void smgr_report(uint8_t action, uint8_t id) __attribute__((unused));    /* periodic REPORT: see below */

/* lavender (mk_snshid.py): which sensors the HID services want; kinds: 0 accel, 1 gyro, 2 mag, 3 light, 4 prox */
#define SNS_KINDS 5
extern "C" void lv_sns_sample(unsigned kind, int32_t x, int32_t y, int32_t z);    /* SweetHID.cpp */
static const uint8_t sns_kind_id[SNS_KINDS] = { 0, 10, 20, 40, 40 }, sns_kind_dt[SNS_KINDS] = { 0, 0, 0, 1, 0 };
static volatile uint32_t sns_want_hz[SNS_KINDS];
static volatile bool sns_dirty;
static bool sns_ready, sns_active[SNS_KINDS + 1];
static uint32_t sns_seen[SNS_KINDS], sns_sent_hz[SNS_KINDS], sns_binds;
static void smgr_buffer(uint8_t action, uint8_t id);

/* one BUFFERING report per sensor kind, id = kind + 1, like the Android HAL (sensors.ssc.so). Light and prox run
 * from the first pass at a fixed lv_sns_lphz (SMGR takes them only then, see qrtr_poll) */
static uint32_t sns_lp_hz = 5, sns_lists, sns_list_at;

static bool
sns_in(unsigned k, uint8_t id)
{
	return k + 1 == id;
}

static uint32_t
sns_hz(unsigned k)
{
	return k >= 3 ? sns_lp_hz : MIN(sns_want_hz[k], 100u);
}

/* a refused (NAK) BUFFERING report is asked again after 1, 2, ... 10 s */
static uint32_t sns_retry_at[SNS_KINDS + 1], sns_naks[SNS_KINDS + 1];

static void
sns_nak(uint8_t id)
{
	sns_active[id] = false;
	for (unsigned k = 0; k < SNS_KINDS; k++) {
		if (sns_in(k, id)) {
			sns_sent_hz[k] = ~0u;           /* differs from any rate: the poll loop adds it again */
		}
	}
	if (sns_naks[id]++ < 30) {
		sns_retry_at[id] = MAX(ms(), 1u) + 1000 * MIN(sns_naks[id], 10u);
	}
	LOG("t=%u.%03u smgr: buffering %u refused (%u), retry in %u s", T, id, sns_naks[id], MIN(sns_naks[id], 10u));
}

extern "C" void
lv_sns_want(unsigned kind, uint32_t hz)
{
	if (kind < SNS_KINDS && sns_want_hz[kind] != hz) {
		sns_want_hz[kind] = hz;
		sns_dirty = true;                       /* picked up by qrtr_poll (the only glink sender thread) */
	}
}
'''), (
    '''smgr_report(uint8_t action)
{''', '''smgr_report(uint8_t action, uint8_t id)
{'''), (
    '''	n = qm_tlv(q, n, 1, &one, 1);
''', '''	n = qm_tlv(q, n, 1, &id, 1);
'''), (
    '''	LOG("t=%u.%03u smgr: report 1 %s, %u items at %u Hz", T, action == 1 ? "add" : "delete", cnt, rate);''',
    '''	LOG("t=%u.%03u smgr: report %u %s, %u items at %u Hz", T, id, action == 1 ? "add" : "delete", cnt, rate);'''), (
    '''	uint8_t one = 1, zero = 0;
	uint16_t rate = action == 1 ? 5 : 0;
''', '''	uint8_t zero = 0;
	uint16_t rate = 0;
''')
, (
    '''	for (uint32_t i = 0; action == 1 && i < sp_n; i++) {
		for (uint8_t dt = 0; dt < (sp_ids[i] == 40 ? 2 : 1); dt++) {
			uint8_t *it = q + ip + cnt * 19;
			bzero(it, 19);
			it[0] = sp_ids[i];
			it[1] = dt;
			it[3] = 2;                      /* SNS_SMGR_DECIMATION_RECENT_SAMPLE */
			cnt++;
		}
	}''', '''	static const uint8_t order[SNS_KINDS] = { 0, 1, 2, 4, 3 };     /* prox (primary) before light */
	for (unsigned j = 0; action == 1 && j < SNS_KINDS; j++) {
		unsigned k = order[j];
		bool found = false;
		for (uint32_t i = 0; i < sp_n; i++) {
			found = found || sp_ids[i] == sns_kind_id[k];
		}
		uint32_t hz = sns_hz(k);
		if (!found || hz == 0 || !sns_in(k, id)) {
			continue;
		}
		uint8_t *it = q + ip + cnt * 19;
		bzero(it, 19);
		it[0] = sns_kind_id[k];
		it[1] = sns_kind_dt[k];
		it[3] = 2;                              /* SNS_SMGR_DECIMATION_RECENT_SAMPLE */
		rate = (uint16_t)MAX((uint32_t)rate, hz);
		cnt++;
	}
	if (action == 1 && cnt == 0) {
		return;
	}''')
, (
    '''	sp_inds++;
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
	}''', '''	sp_inds++;
	if (msg == 0x03 && v != NULL && l >= 1 && v[0] != 0) {
		uint32_t isz = (uint32_t)(l - 1) / v[0];
		for (uint32_t i = 0; i < v[0] && isz >= 14; i++) {
			sns_item(v[1 + i * isz], v[2 + i * isz], v + 3 + i * isz);
		}
	}
	/* BUFFERING_IND (0x22): 0x01 ReportId, 0x02 Indices { u8 n, 12-byte { SensorId, DataType, FirstSampleIdx,
	 * SampleCount, u32 FirstSampleTimestamp, u32 SamplingRate } }, 0x03 Samples { u8 n, 16-byte { s32 Data[3],
	 * u16 TimeStampOffset, Flags, Quality } }: every sample goes on, in order */
	uint16_t li = 0, ls = 0;
	const uint8_t *ix = qm_find(d, len, 2, &li), *sm = qm_find(d, len, 3, &ls);
	if (msg == 0x22 && sns_binds++ < 2) {
		smgr_hex("bind", d, len);
	}
	for (uint32_t i = 0; msg == 0x22 && ix != NULL && sm != NULL && ls >= 1 && i < ix[0] && 1 + (i + 1) * 12 <= li; i++) {
		const uint8_t *e = ix + 1 + i * 12;
		for (uint32_t j = e[2]; j < (uint32_t)e[2] + e[3] && j < sm[0] && 1 + (j + 1) * 16 <= ls; j++) {
			sns_item(e[0], e[1], sm + 1 + j * 16);
		}
	}'''), (
    '''/* REPORT_IND (0x03): 0x01 ReportId''', '''/* lavender (mk_snshid.py): one SMGR sample (Q16 Data[3]) to the HID services */
static void
sns_item(uint8_t sid, uint8_t dt, const uint8_t *data)
{
	int32_t x, y, z;

	memcpy(&x, data, 4);
	memcpy(&y, data + 4, 4);
	memcpy(&z, data + 8, 4);
	for (unsigned k = 0; k < SNS_KINDS; k++) {
		if (sid != sns_kind_id[k] || dt != sns_kind_dt[k]) {
			continue;
		}
		if (sns_seen[k]++ % 600 == 0 || (k >= 3 && sns_seen[k] <= 10)) {    /* first ones, then every 600th */
			LOG("t=%u.%03u smgr: sample %u of kind %u: %d %d %d (x1000)", T, sns_seen[k], k,
			    (int)(((int64_t)x * 1000) >> 16), (int)(((int64_t)y * 1000) >> 16), (int)(((int64_t)z * 1000) >> 16));
		}
		lv_sns_sample(k, x, y, z);
	}
}

/* BUFFERING (0x21) as the Android HAL asks for its sensors (sensors.ssc.so SMGRPrepareAddMsg): one item per
 * report; 0x01 ReportId, 0x02 Action, 0x03 ReportRate u32 Q16 Hz, 0x04 { u8 n, n x { SensorId, DataType, Decimation
 * (3 = filter), Calibration (0 = full), u16 SamplingRate Hz, u16 SampleQuality (1) } } */
static void
smgr_buffer(uint8_t action, uint8_t id)
{
	static uint32_t alscal = 0;                         /* lv_sns_alscal: 0 full, 1 factory, 2 raw */
	unsigned k = id - 1u;
	bool found = false;
	(void)PE_parse_boot_argn("lv_sns_alscal", &alscal, sizeof(alscal));
	uint32_t cal = k == 3 ? alscal : 0;
	for (uint32_t i = 0; i < sp_n; i++) {
		found = found || sp_ids[i] == sns_kind_id[k];
	}
	if (k >= SNS_KINDS || !found) {
		return;
	}
	uint32_t n = 0, hz = action != 1 ? 0 : sns_hz(k) != 0 ? sns_hz(k) : 10, rate = hz << 16;   /* 10: accel opener */
	uint8_t q[40], it[9] = { (uint8_t)(action == 1), sns_kind_id[k], sns_kind_dt[k], 3, (uint8_t)cal, (uint8_t)hz,
	    (uint8_t)(hz >> 8), 1, 0 };

	n = qm_tlv(q, n, 1, &id, 1);
	n = qm_tlv(q, n, 2, &action, 1);
	n = qm_tlv(q, n, 3, &rate, 4);
	n = qm_tlv(q, n, 4, it, action == 1 ? 9 : 1);
	smgr_req(0x21, q, n);
	LOG("t=%u.%03u smgr: buffering %u %s, kind %u at %u Hz, cal %u", T, id, action == 1 ? "add" : "delete", k, hz, cal);
}

/* REPORT_IND (0x03): 0x01 ReportId'''), (
    '''	} else if (msg == 0x02) {
		smgr_hex("report", d, len);''', '''	} else if (msg == 0x21) {                   /* lavender (mk_snshid.py): BUFFERING, a NAK is retried */
		const uint8_t *rid = qm_find(d, len, 0x10, &l);
		smgr_hex("buffering", d, len);
		if (r != NULL && rid != NULL && rid[0] >= 1 && rid[0] <= SNS_KINDS) {
			if (r[0] != 0) {
				sns_nak(rid[0]);
			} else {
				sns_naks[rid[0]] = 0;
			}
		}
	} else if (msg == 0x02) {
		smgr_hex("report", d, len);'''), (
    '''			o += 2 + nl;
		}
		smgr_report(1);''', '''			o += 2 + nl;
		}
		bool pl = false;                        /* lavender (mk_snshid.py) */
		for (uint32_t i = 0; i < sp_n; i++) {
			pl = pl || sp_ids[i] == 40;
		}
		if (!pl && sns_lists++ < 10) {          /* PROX_LIGHT missing on ~1 boot in 6: ask again, light/prox */
			sns_list_at = ms() + 1000;          /* must come in the first burst (qrtr_poll) */
			LOG("t=%u.%03u smgr: no PROX_LIGHT yet, asking again in 1 s", T);
		} else {
			(void)PE_parse_boot_argn("lv_sns_lphz", &sns_lp_hz, sizeof(sns_lp_hz));
			sns_lp_hz = MIN(MAX(sns_lp_hz, 1u), 15u);
			sns_ready = true;                   /* reports follow the HID clients */
			sns_dirty = true;
		}'''), (
    '''	if (q_hello_rx && !sr_announced) {''', '''	for (uint8_t id = 1; id <= SNS_KINDS; id++) { /* lavender (mk_snshid.py) */
		if (sns_retry_at[id] != 0 && ms() >= sns_retry_at[id]) {
			sns_retry_at[id] = 0;
			sns_dirty = true;
		}
	}
	if (sns_list_at != 0 && ms() >= sns_list_at) {
		sns_list_at = 0;
		sp_n = 0;
		smgr_req(0x05, NULL, 0);
		LOG("t=%u.%03u smgr: asked for all sensors again (%u)", T, sns_lists);
	}
	if (sns_ready && sns_dirty) {
		sns_dirty = false;
		/* SMGR takes light/prox only in the client's first burst, right behind an accel add (runs pwf0, pwg1).
		   Once accel has streamed they are refused (AckNak 4) - also after deleting it and waiting 500 ms (pwi3) -
		   and added before accel they are acked but silent (pwi0). So the first pass adds accel (briefly, if
		   nobody wants it yet), prox and light at a fixed lv_sns_lphz, and light/prox stay on from then on. */
		bool lp = false, kick = false;
		for (unsigned k = 3; k < SNS_KINDS; k++) {
			lp = lp || sns_hz(k) != sns_sent_hz[k];
		}
		for (uint8_t j = 1; j <= SNS_KINDS; j++) {
			uint8_t id = j == 1 ? 1 : j <= 3 ? 7 - j : j - 2;   /* accel (1), prox (5), light (4), gyro, mag */
			bool any = false, same = true;
			for (unsigned k = 0; k < SNS_KINDS; k++) {
				if (sns_in(k, id)) {
					any = any || sns_hz(k) != 0;
					same = same && sns_hz(k) == sns_sent_hz[k];
				}
			}
			if (id == 1 && lp && !any) {
				any = kick = true;              /* accel only as the opener, deleted on the next pass */
			}
			if (same && !kick) {
				continue;
			}
			if (sns_active[id]) {
				smgr_buffer(2, id);
			}
			if (any) {
				smgr_buffer(1, id);
			}
			sns_active[id] = any;
			for (unsigned k = 0; k < SNS_KINDS; k++) {
				if (sns_in(k, id)) {
					sns_sent_hz[k] = sns_hz(k);
				}
			}
		}
		if (kick) {
			sns_sent_hz[0] = ~0u;               /* the opener goes again on the retry pass in 1 s */
			sns_retry_at[1] = ms() + 1000;
		}
		LOG("t=%u.%03u smgr: wanted Hz accel %u gyro %u mag %u light %u prox %u", T, sns_want_hz[0], sns_want_hz[1],
		    sns_want_hz[2], sns_want_hz[3], sns_want_hz[4]);
	}
	if (q_hello_rx && !sr_announced) {''')])

patch(f'{tree}/iokit/KernelConfigTables.cpp', [(
    '''    "     'IOMatchCategory' = SweetHIDThermal;"
    "   },"
''', '''    "     'IOMatchCategory' = SweetHIDThermal;"
    "   },"
    "   {"
    "     'IOClass'         = SweetHIDSensors;"
    "     'IOProviderClass' = IOResources;"
    "     'IOMatchCategory' = SweetHIDSensors;"
    "   },"
''')])

patch(f'{tree}/iokit/Kernel/arm/hid/IOHIDEventService.h', [(
    '''	virtual IOReturn        setProperties(OSObject *properties) APPLE_KEXT_OVERRIDE;
''', '''	virtual IOReturn        setProperties(OSObject *properties) APPLE_KEXT_OVERRIDE;
	/* lavender (mk_snshid.py): the same, knowing which user client sent them */
	virtual IOReturn        setClientProperties(OSObject *properties, IOService *client);
''')])

patch(f'{tree}/iokit/Kernel/arm/hid/IOHIDEventServiceUserClient.cpp', [(
    '''    return _owner ? _owner->setProperties(properties) : kIOReturnOffline;''',
    '''    return _owner ? _owner->setClientProperties(properties, this) : kIOReturnOffline;''')])

patch(f'{tree}/iokit/Kernel/arm/hid/SweetHID.cpp', [(
    '''UInt32
IOHIDEventService::getPrimaryUsagePage()
{''', '''IOReturn
IOHIDEventService::setClientProperties(OSObject *properties, IOService *client __unused)
{
	return setProperties(properties);
}

UInt32
IOHIDEventService::getPrimaryUsagePage()
{'''), (
    '''/* key: 0 power (side button), 1 volume up, 2 volume down, 3 home */''', '''/*
 * lavender (mk_snshid.py): accelerometer, gyroscope, compass, ambient light, proximity and device orientation
 * from the ADSP sensor manager (TopazAudio.cpp) for locationd, backboardd and CoreBrightness.
 */
extern "C" void lv_sns_want(unsigned kind, uint32_t hz);             /* TopazAudio.cpp */

enum { LVS_ACCEL, LVS_GYRO, LVS_MAG, LVS_LIGHT, LVS_PROX, LVS_ORIENT, LVS_N };

static const struct {
	const char *name;
	UInt32 page, usage, def_hz;
} lv_sns_map[LVS_N] = {
	{ "Accelerometer", 0xff00, 3, 20 },
	{ "Gyroscope", 0xff00, 9, 20 },
	{ "Compass", 0xff00, 0xa, 20 },
	{ "ALS", 0xff00, 4, 5 },
	{ "Proximity", 0xff00, 8, 5 },
	{ "Orientation", 0x20, 0x8a, 10 },
};

class SweetHIDSensor;
static SweetHIDSensor *lv_sns_svc[LVS_N];
static IOLock *lv_sns_lock;
static uint32_t lv_sns_prox_always;
static void lv_sns_update(void);

class SweetHIDSensor : public IOHIDEventService {
	OSDeclareDefaultStructors(SweetHIDSensor);
public:
	unsigned fKind;
	IOService *fCli[8];                     /* user clients that set ReportInterval, and their interval (us) */
	uint32_t fCliUs[8];
	uint32_t fProxMode;
	uint32_t fOrient;                       /* 100 unknown, 101-106 */
	IOHIDEvent *fLast;
	bool fSeen;
	virtual IOHIDEvent *copyEvent(IOHIDEventType type, IOHIDEvent *matching, IOOptionBits options) APPLE_KEXT_OVERRIDE;
	virtual IOReturn setClientProperties(OSObject *properties, IOService *client) APPLE_KEXT_OVERRIDE;
	/* set straight on the registry entry (no user client): kept as the service's own entry */
	virtual IOReturn setProperties(OSObject *properties) APPLE_KEXT_OVERRIDE { return setClientProperties(properties, this); }
	void post(IOHIDEvent *event);
	uint32_t wantHz();
	bool isOpen() { return handleIsOpen(NULL); }
protected:
	virtual bool handleOpen(IOService *client, IOOptionBits options, void *argument) APPLE_KEXT_OVERRIDE;
	virtual void handleClose(IOService *client, IOOptionBits options) APPLE_KEXT_OVERRIDE;
	virtual UInt32 getPrimaryUsagePage() APPLE_KEXT_OVERRIDE { return lv_sns_map[fKind].page; }
	virtual UInt32 getPrimaryUsage() APPLE_KEXT_OVERRIDE { return lv_sns_map[fKind].usage; }
	virtual UInt32 getProductID() APPLE_KEXT_OVERRIDE { return 0x200 + fKind; }
	virtual OSString *getProduct() APPLE_KEXT_OVERRIDE { return OSString::withCString(lv_sns_map[fKind].name); }
	virtual OSString *getTransport() APPLE_KEXT_OVERRIDE { return OSString::withCString("LV-SSC"); }
	virtual UInt32 getReportInterval() APPLE_KEXT_OVERRIDE { return 1000000 / lv_sns_map[fKind].def_hz; }
};
OSDefineMetaClassAndStructors(SweetHIDSensor, IOHIDEventService);

/*
 * Several processes share a service (locationd and backboardd both open the accelerometer) and each pushes its own
 * ReportInterval (run sh2: 16667 and 0 alternating every 250 ms), so it is kept per user client. The rate is the
 * fastest asked for; 0 = this client wants none. A client that never set one: motion sensors stay off for it
 * (locationd opens them all and sets an interval when it needs data), light/prox/orientation run at the default.
 */
uint32_t
SweetHIDSensor::wantHz()
{
	uint32_t hz = 0;

	if (fKind == LVS_PROX && fProxMode == 0 && lv_sns_prox_always == 0) {
		return 0;
	}
	IOLockLock(_clientLock);
	for (unsigned i = 0; i < _clients->getCount(); i++) {
		IOHIDEventServiceClient *data = (IOHIDEventServiceClient *)_clients->getObject(i);
		uint32_t h = fKind <= LVS_MAG ? 0 : lv_sns_map[fKind].def_hz;
		for (unsigned j = 0; j < 8; j++) {
			if (fCli[j] != NULL && fCli[j] == data->client) {
				/* 0: off for motion and orientation (locationd switches orientation with 1/0 us); CoreBrightness
				 * sets 0 on the ALS once and nothing else (run sh3), so light and prox keep their default */
				h = fCliUs[j] != 0 ? (fCliUs[j] >= 1000000 ? 1 : 1000000 / fCliUs[j]) :
				    (fKind <= LVS_MAG || fKind == LVS_ORIENT ? 0 : lv_sns_map[fKind].def_hz);
			}
		}
		hz = h > hz ? h : hz;
	}
	for (unsigned j = 0; j < 8 && _clients->getCount() != 0; j++) {
		if (fCli[j] == this && fCliUs[j] != 0) {        /* set on the service itself, while anyone has it open */
			/* (an interval set this way only adds; 0 here changes nothing) */
			uint32_t h = fCliUs[j] >= 1000000 ? 1 : 1000000 / fCliUs[j];
			hz = h > hz ? h : hz;
		}
	}
	IOLockUnlock(_clientLock);
	return hz;
}

bool
SweetHIDSensor::handleOpen(IOService *client, IOOptionBits options, void *argument)
{
	bool ok = IOHIDEventService::handleOpen(client, options, argument);
	lv_sns_update();
	return ok;
}

void
SweetHIDSensor::handleClose(IOService *client, IOOptionBits options)
{
	IOHIDEventService::handleClose(client, options);
	IOLockLock(lv_sns_lock);
	for (unsigned j = 0; j < 8; j++) {
		if (fCli[j] == client) {
			fCli[j] = NULL;
		}
	}
	IOLockUnlock(lv_sns_lock);
	lv_sns_update();
}

IOReturn
SweetHIDSensor::setClientProperties(OSObject *properties, IOService *client)
{
	OSDictionary *d = OSDynamicCast(OSDictionary, properties);
	OSNumber *n;
	bool changed = false;
	uint32_t us = 0;

	if (d == NULL) {
		return kIOReturnBadArgument;
	}
	if ((n = OSDynamicCast(OSNumber, d->getObject(kIOHIDReportIntervalKey))) != NULL) {
		unsigned j, free_j = 8;
		us = n->unsigned32BitValue();
		IOLockLock(lv_sns_lock);
		for (j = 0; j < 8 && fCli[j] != client; j++) {
			free_j = (fCli[j] == NULL && free_j == 8) ? j : free_j;
		}
		j = j < 8 ? j : free_j;
		if (j < 8) {
			changed = fCli[j] != client || fCliUs[j] != us;
			fCli[j] = client;
			fCliUs[j] = us;
		}
		IOLockUnlock(lv_sns_lock);
	}
	if ((n = OSDynamicCast(OSNumber, d->getObject("ProxDetectionMode"))) != NULL) {
		changed = changed || fProxMode != n->unsigned32BitValue();
		fProxMode = n->unsigned32BitValue();
	}
	if (changed) {
		IOLog("sns hid: %s client %p ReportInterval %u us, prox mode %u\\n", lv_sns_map[fKind].name, client, us,
		    fProxMode);
		lv_sns_update();
	}
	return kIOReturnSuccess;                /* GyroProperties, IOHIDCompasssResetDAC, ALS modes: accepted */
}

IOHIDEvent *
SweetHIDSensor::copyEvent(IOHIDEventType type, IOHIDEvent *matching __unused, IOOptionBits options __unused)
{
	IOHIDEvent *e;

	IOLockLock(lv_sns_lock);
	e = fLast;
	if (e != NULL && e->getType() == type) {
		e->retain();
	} else {
		e = NULL;
	}
	IOLockUnlock(lv_sns_lock);
	return e;
}

void
SweetHIDSensor::post(IOHIDEvent *event)
{
	IOHIDEvent *old;

	if (event == NULL) {
		return;
	}
	IOLockLock(lv_sns_lock);
	old = fLast;
	fLast = event;
	event->retain();
	IOLockUnlock(lv_sns_lock);
	OSSafeReleaseNULL(old);
	if (!fSeen) {
		fSeen = true;
		IOLog("sns hid: %s first event\\n", lv_sns_map[fKind].name);
	}
	dispatchEvent(event);
	event->release();
}

/* the sensor set follows the open services; orientation needs the accelerometer */
static void
lv_sns_update(void)
{
	uint32_t hz[LVS_N] = { 0 };

	for (unsigned k = 0; k < LVS_N; k++) {
		hz[k] = lv_sns_svc[k] != NULL ? lv_sns_svc[k]->wantHz() : 0;
	}
	if (hz[LVS_ORIENT] != 0) {
		hz[LVS_ACCEL] = hz[LVS_ACCEL] < 10 ? 10 : hz[LVS_ACCEL];
	}
	for (unsigned k = 0; k < LVS_ORIENT; k++) {
		lv_sns_want(k, hz[k]);
	}
}

/* Q16 sample from SMGR (Android frame) -> HID events; called on the TopazAudio thread */
extern "C" void
lv_sns_sample(unsigned kind, int32_t x, int32_t y, int32_t z)
{
	uint64_t ts = mach_absolute_time();
	SweetHIDSensor *s = kind < LVS_N ? lv_sns_svc[kind] : NULL;

	switch (kind) {
	case LVS_ACCEL: {
		/* m/s2 (+g face up) -> g (-1 face up) */
		IOFixed gx = (IOFixed)(-(int64_t)x * 10000 / 98067), gy = (IOFixed)(-(int64_t)y * 10000 / 98067);
		IOFixed gz = (IOFixed)(-(int64_t)z * 10000 / 98067);
		if (s != NULL && s->isOpen()) {
			s->post(IOHIDEvent::accelerometerEvent(ts, gx, gy, gz));
		}
		SweetHIDSensor *o = lv_sns_svc[LVS_ORIENT];
		if (o != NULL && o->isOpen()) {
			int32_t ax = gx < 0 ? -gx : gx, ay = gy < 0 ? -gy : gy, az = gz < 0 ? -gz : gz;
			uint32_t now = o->fOrient;
			const int32_t on = 0x0000b333;      /* 0.7 g: the axis must clearly point at the ground */
			if (az > on && az > ax && az > ay) {
				now = gz < 0 ? 105 : 106;       /* face up / face down */
			} else if (ay > on && ay > ax) {
				now = gy < 0 ? 101 : 102;       /* portrait / upside down */
			} else if (ax > on && ax > ay) {
				now = gx > 0 ? 103 : 104;       /* landscape left (top to the left) / right */
			}
			if (now != o->fOrient) {
				o->fOrient = now;
				IOHIDEvent *e = IOHIDEvent::orientationEvent(ts, kIOHIDOrientationTypeCMUsage);
				if (e != NULL) {
					e->setIntegerValue(kIOHIDEventFieldOrientationDeviceOrientationUsage, (SInt32)now);
				}
				IOLog("sns hid: orientation %u\\n", now);
				o->post(e);
			}
		}
		break;
	}
	case LVS_GYRO:
		if (s != NULL && s->isOpen()) {
			s->post(IOHIDEvent::gyroEvent(ts, x, y, z));
		}
		break;
	case LVS_MAG:
		if (s != NULL && s->isOpen()) {
			s->post(IOHIDEvent::compassEvent(ts, x * 100, y * 100, z * 100));
		}
		break;
	case LVS_LIGHT:
		if (s != NULL && s->isOpen()) {
			s->post(IOHIDEvent::ambientLightSensorEvent(ts, (UInt32)(x < 0 ? 0 : x >> 16)));
		}
		break;
	case LVS_PROX:
		if (s != NULL && s->wantHz() != 0) {    /* also sampled for the light sensor */
			s->post(IOHIDEvent::proximityEvent(ts, (IOHIDProximityDetectionMask)(x != 0 ? 0x40 : 0),
			    (UInt32)(y < 0 ? 0 : y >> 16)));
		}
		break;
	}
}

class SweetHIDSensors : public IOService {
	OSDeclareDefaultStructors(SweetHIDSensors);
public:
	virtual bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};
OSDefineMetaClassAndStructors(SweetHIDSensors, IOService);

bool
SweetHIDSensors::start(IOService *provider)
{
	uint32_t on = 1;
	unsigned n = 0;

	(void)PE_parse_boot_argn("lv_sns_hid", &on, sizeof(on));
	(void)PE_parse_boot_argn("lv_sns_prox", &lv_sns_prox_always, sizeof(lv_sns_prox_always));
	if (!on || !IOService::start(provider) || (lv_sns_lock = IOLockAlloc()) == NULL) {
		return false;
	}
	for (unsigned k = 0; k < LVS_N; k++) {
		SweetHIDSensor *s = OSTypeAlloc(SweetHIDSensor);
		if (s == NULL) {
			continue;
		}
		s->fKind = k;
		s->fOrient = 100;
		if (s->init() && s->attach(this)) {
			if (s->start(this)) {
				if (k == LVS_PROX) {
					s->setProperty("Placement", 1ULL, 32);
				}
				s->retain();                    /* kept: the services are never terminated */
				lv_sns_svc[k] = s;
				s->registerService();
				n++;
			} else {
				s->detach(this);
			}
		}
		s->release();
	}
	registerService();
	IOLog("sns hid: %u sensor services (lv_sns_hid)\\n", n);
	return true;
}

/* key: 0 power (side button), 1 volume up, 2 volume down, 3 home */''')])
print('ok')
