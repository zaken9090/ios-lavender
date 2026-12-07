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
SweetHIDSensors (IOResources personality) publishes them (Transport "LV-SSC", Built-In). A sensor runs while one of
its services is open: at the client's ReportInterval (us), else a default (motion 20 Hz, light/prox 5 Hz);
orientation keeps the accelerometer at >= 10 Hz. TopazAudio (SMGR client from 1291) keeps one SMGR report with the
wanted sensors at the highest wanted rate, re-sent from its poll loop when the set changes (lv_sns_want), and hands
every sample to lv_sns_sample. Axes: SMGR uses the Android frame (+9.8 m/s2 on z face up); iOS reports -1 g, so
the accelerometer is negated and scaled to g; magnetometer Gauss -> uT (x100).

boot-args: lv_sns_hid=0: no HID services (the 1291 boot list stays); lv_sns_prox=1: proximity runs while open even
with ProxDetectionMode 0.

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
static void smgr_report(uint8_t action);

/* lavender (mk_snshid.py): which sensors the HID services want; kinds: 0 accel, 1 gyro, 2 mag, 3 light, 4 prox */
#define SNS_KINDS 5
extern "C" void lv_sns_sample(unsigned kind, int32_t x, int32_t y, int32_t z);    /* SweetHID.cpp */
static const uint8_t sns_kind_id[SNS_KINDS] = { 0, 10, 20, 40, 40 }, sns_kind_dt[SNS_KINDS] = { 0, 0, 0, 1, 0 };
static volatile uint32_t sns_want_hz[SNS_KINDS];
static volatile bool sns_dirty;
static bool sns_ready, sns_active;
static uint32_t sns_seen[SNS_KINDS];

extern "C" void
lv_sns_want(unsigned kind, uint32_t hz)
{
	if (kind < SNS_KINDS && sns_want_hz[kind] != hz) {
		sns_want_hz[kind] = hz;
		sns_dirty = true;                       /* picked up by qrtr_poll (the only glink sender thread) */
	}
}
'''), (
    '''	uint16_t rate = action == 1 ? 5 : 0;
''', '''	uint16_t rate = 0;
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
	}''', '''	/* SMGR wants the primary data type of a sensor in the report with its secondary one (run sh1: light alone was
	 * refused, reason 0x10): prox (40/0) goes in before light (40/1) whenever light is wanted */
	static const uint8_t order[SNS_KINDS] = { 0, 1, 2, 4, 3 };
	for (unsigned j = 0; action == 1 && j < SNS_KINDS; j++) {
		unsigned k = order[j];
		bool found = false;
		for (uint32_t i = 0; i < sp_n; i++) {
			found = found || sp_ids[i] == sns_kind_id[k];
		}
		uint32_t hz = sns_want_hz[k] != 0 ? sns_want_hz[k] : (k == 4 ? sns_want_hz[3] : 0);
		if (!found || hz == 0) {
			continue;
		}
		uint8_t *it = q + ip + cnt * 19;
		bzero(it, 19);
		it[0] = sns_kind_id[k];
		it[1] = sns_kind_dt[k];
		it[3] = 2;                              /* SNS_SMGR_DECIMATION_RECENT_SAMPLE */
		rate = (uint16_t)MAX((uint32_t)rate, MIN(hz, 100u));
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
			const uint8_t *it = v + 1 + i * isz;
			int32_t x, y, z;
			memcpy(&x, it + 2, 4);
			memcpy(&y, it + 6, 4);
			memcpy(&z, it + 10, 4);
			for (unsigned k = 0; k < SNS_KINDS; k++) {
				if (it[0] != sns_kind_id[k] || it[1] != sns_kind_dt[k]) {
					continue;
				}
				if (sns_seen[k]++ % 600 == 0) {         /* the first one, then about every 30-120 s */
					LOG("t=%u.%03u smgr: sample %u of kind %u: %d %d %d (x1000)", T, sns_seen[k], k,
					    (int)(((int64_t)x * 1000) >> 16), (int)(((int64_t)y * 1000) >> 16),
					    (int)(((int64_t)z * 1000) >> 16));
				}
				lv_sns_sample(k, x, y, z);
			}
		}
	}'''), (
    '''			o += 2 + nl;
		}
		smgr_report(1);''', '''			o += 2 + nl;
		}
		sns_ready = true;                       /* lavender (mk_snshid.py): reports follow the HID clients */
		sns_dirty = true;'''), (
    '''	if (q_hello_rx && !sr_announced) {''', '''	if (sns_ready && sns_dirty) {                 /* lavender (mk_snshid.py) */
		bool any = false;
		sns_dirty = false;
		for (unsigned k = 0; k < SNS_KINDS; k++) {
			any = any || sns_want_hz[k] != 0;
		}
		if (sns_active) {
			smgr_report(2);
		}
		if (any) {
			smgr_report(1);
		}
		sns_active = any;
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

patch(f'{tree}/iokit/Kernel/arm/hid/SweetHID.cpp', [(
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
	uint32_t fIntervalUs;                   /* 0: not set by a client */
	uint32_t fProxMode;
	uint32_t fOrient;                       /* 100 unknown, 101-106 */
	IOHIDEvent *fLast;
	bool fSeen;
	virtual IOHIDEvent *copyEvent(IOHIDEventType type, IOHIDEvent *matching, IOOptionBits options) APPLE_KEXT_OVERRIDE;
	virtual IOReturn setProperties(OSObject *properties) APPLE_KEXT_OVERRIDE;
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

uint32_t
SweetHIDSensor::wantHz()
{
	if (!isOpen()) {
		return 0;
	}
	if (fKind == LVS_PROX && fProxMode == 0 && lv_sns_prox_always == 0) {
		return 0;
	}
	if (fIntervalUs != 0) {
		return fIntervalUs >= 1000000 ? 1 : 1000000 / fIntervalUs;
	}
	return lv_sns_map[fKind].def_hz;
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
	lv_sns_update();
}

IOReturn
SweetHIDSensor::setProperties(OSObject *properties)
{
	OSDictionary *d = OSDynamicCast(OSDictionary, properties);
	OSNumber *n;
	bool changed = false;

	if (d == NULL) {
		return kIOReturnBadArgument;
	}
	if ((n = OSDynamicCast(OSNumber, d->getObject(kIOHIDReportIntervalKey))) != NULL) {
		changed = fIntervalUs != n->unsigned32BitValue();
		fIntervalUs = n->unsigned32BitValue();
	}
	if ((n = OSDynamicCast(OSNumber, d->getObject("ProxDetectionMode"))) != NULL) {
		changed = changed || fProxMode != n->unsigned32BitValue();
		fProxMode = n->unsigned32BitValue();
	}
	if (changed) {
		IOLog("sns hid: %s ReportInterval %u us, prox mode %u\\n", lv_sns_map[fKind].name, fIntervalUs, fProxMode);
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
