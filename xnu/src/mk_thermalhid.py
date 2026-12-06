"""lavender: temperature sensors for thermalmonitord (patch 1284).

thermalmonitord found no sensor at all: TSENS was only logged by the kernel. It takes HID event services with
the usage pair 0xff00/5 (AppleVendor temperature) whose Product is a matchName of the product's plist
(/System/Library/ThermalMonitor/D22AP-Info.plist) and reads each with IOHIDServiceClientCopyEvent(type 15),
level in degrees C. TG0B (battery) it already takes from IOPMPowerSource "Temperature" (SweetBattery).

New: SweetHIDThermal (IOResources personality) publishes one SweetHIDTemp service per name below; copyEvent
answers kIOHIDEventTypeTemperature with a fresh reading:
  PMGR SOC Die Temp Sensor0  TSENS 3-6 (Gold cores)          Sensor1  TSENS 0,7,9-13 (rest of the SoC)
  PMGR SOC Die Temp Sensor2  TSENS 8 (GPU)                   Sensor3  TSENS 8 (GPU; Th3x is a GPU sensor)
  ACC Temp Sensor0           TSENS 1,2 (Silver)              Sensor1  TSENS 3,4   Sensor2  TSENS 5,6
  plain name and "Avg: " = mean of the valid sensors, "Max: " = the hottest.
  PMU tdev1-5, PMU tcal, PMU tjunc: the iPhone's board thermistors; here the battery thermistor (fuel gauge),
  the only board temperature read so far (die sensors there would read 20-30 C too hot for the skin loops).
  TG0B, TG0V: the gas gauge's battery temperature, also from the battery thermistor. Without a "TG0B" HID service
  thermalmonitord counts its sensor set as partial ("Could not discover all sensors in HID", run th1) although
  IOPMPowerSource has "Temperature". (With base boot-arg sweetbattery=0 the battery reads a fixed 25 C.)
  mic1, mic2, NAND CH0 temp: also the battery thermistor. The plist's expected mask (run th2: current 0x43fffffffff,
  expected 0x67fffffffff) needs mic1 and NAND CH0 temp too. mic1/mic2 are callback sensors (callbackInterval 4,
  mic1 with a watchdog): thermalmonitord waits for events instead of asking, so SweetHIDThermal pushes a
  temperature event to their open clients every lv_temp_push_ms (2000). Not published: Tarc (wireless-charging
  coil; the phone has none, its staleDefault covers it).
Each service logs its first read ("temp hid: 'NAME' first read: T C"). lv_temp_hid=0: none published.

usage: python mk_thermalhid.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/LavenderThermal.cpp', [(
    '''static uint32_t period_s = 30;
''',
    '''static uint32_t period_s = 30;

/* lavender (mk_thermalhid.py): one reading for SweetHIDTemp (thermalmonitord): mean or hottest of the valid
 * sensors in mask, tenths of a degree C; -1 if none of them is valid */
extern "C" int lv_tsens_read(uint32_t mask, int max, int *tenths);
extern "C" int
lv_tsens_read(uint32_t mask, int max, int *tenths)
{
	volatile uint32_t *m = tm;
	if (m == NULL) {
		m = (volatile uint32_t *)ml_io_map(TSENS_TM_PA, 0x1000);
		if (m == NULL) {
			return -1;
		}
		tm = m;                                 /* a second racing map only costs one page of VA, once */
	}
	int hot = -10000, sum = 0, n = 0;
	for (unsigned i = 0; i < TSENS_SENSORS; i++) {
		if (!(mask & (1u << i))) {
			continue;
		}
		uint32_t v = m[(0xA0 + 4 * i) / 4];
		if (!(v & (1u << 21))) {
			continue;
		}
		int t = (int)(v & 0xfff);
		if (t & 0x800) {
			t -= 0x1000;
		}
		sum += t;
		n++;
		hot = t > hot ? t : hot;
	}
	if (n == 0) {
		return -1;
	}
	*tenths = max ? hot : sum / n;
	return 0;
}
'''), (
    '''	tm = (volatile uint32_t *)ml_io_map(TSENS_TM_PA, 0x1000);
	if (tm == NULL) {''',
    '''	if (tm == NULL) {
		tm = (volatile uint32_t *)ml_io_map(TSENS_TM_PA, 0x1000);
	}
	if (tm == NULL) {''')])

patch(f'{tree}/iokit/Kernel/arm/SweetBattery.cpp', [(
    '''extern "C" int lv_pmic_byte(int write, unsigned addr, uint8_t *val);
''',
    '''extern "C" int lv_pmic_byte(int write, unsigned addr, uint8_t *val);

/* lavender (mk_thermalhid.py): the battery thermistor for SweetHIDTemp's "PMU tdev" sensors */
static volatile int sweet_batt_tenths_now = 250;
extern "C" int sweet_batt_tenths(void);
extern "C" int
sweet_batt_tenths(void)
{
	return sweet_batt_tenths_now;
}
'''), (
    '''	fTenths = ((kelvin4 + 2) / 4 - 273) * 10;
''',
    '''	fTenths = ((kelvin4 + 2) / 4 - 273) * 10;
	sweet_batt_tenths_now = fTenths;
''')])

patch(f'{tree}/iokit/KernelConfigTables.cpp', [(
    '''    "     'IOMatchCategory' = SweetHIDTouch;"
    "   },"
''',
    '''    "     'IOMatchCategory' = SweetHIDTouch;"
    "   },"
    "   {"
    "     'IOClass'         = SweetHIDThermal;"
    "     'IOProviderClass' = IOResources;"
    "     'IOMatchCategory' = SweetHIDThermal;"
    "   },"
''')])

patch(f'{tree}/iokit/Kernel/arm/hid/SweetHID.cpp', [(
    '''/* key: 0 power (side button), 1 volume up, 2 volume down, 3 home */''',
    '''/*
 * lavender (mk_thermalhid.py): temperature sensors for thermalmonitord. It reads HID services with the usage
 * pair 0xff00/5 whose Product is a matchName of /System/Library/ThermalMonitor/D22AP-Info.plist, through
 * copyEvent(kIOHIDEventTypeTemperature). Die sensors from TSENS, the board ("PMU tdev") ones from the battery
 * thermistor. lv_temp_hid=0: none published.
 */
extern "C" int lv_tsens_read(uint32_t mask, int max, int *tenths);    /* LavenderThermal.cpp */
extern "C" int sweet_batt_tenths(void);                               /* SweetBattery.cpp */

#define LV_TEMP_BATTERY     0u                  /* mask 0: the battery thermistor */
#define LV_TS_GOLD          0x0078u             /* TSENS 3-6: Gold cores */
#define LV_TS_REST          0x3e81u             /* TSENS 0, 7, 9-13 */
#define LV_TS_GPU           0x0100u             /* TSENS 8 */
#define LV_TS_SILVER        0x0006u             /* TSENS 1, 2 */
#define LV_TS_GOLD01        0x0018u
#define LV_TS_GOLD23        0x0060u

static const struct {
	const char *name;
	uint32_t mask;
	int max;                                /* 1: hottest, 0: mean; 2: mean, pushed as events */
} lv_temp_hid_map[] = {
	{ "PMGR SOC Die Temp Sensor0", LV_TS_GOLD, 0 }, { "Avg: PMGR SOC Die Temp Sensor0", LV_TS_GOLD, 0 },
	{ "Max: PMGR SOC Die Temp Sensor0", LV_TS_GOLD, 1 },
	{ "PMGR SOC Die Temp Sensor1", LV_TS_REST, 0 }, { "Avg: PMGR SOC Die Temp Sensor1", LV_TS_REST, 0 },
	{ "Max: PMGR SOC Die Temp Sensor1", LV_TS_REST, 1 },
	{ "PMGR SOC Die Temp Sensor2", LV_TS_GPU, 0 }, { "Avg: PMGR SOC Die Temp Sensor2", LV_TS_GPU, 0 },
	{ "Max: PMGR SOC Die Temp Sensor2", LV_TS_GPU, 1 },
	{ "PMGR SOC Die Temp Sensor3", LV_TS_GPU, 0 }, { "Avg: PMGR SOC Die Temp Sensor3", LV_TS_GPU, 0 },
	{ "Max: PMGR SOC Die Temp Sensor3", LV_TS_GPU, 1 },
	{ "ACC Temp Sensor0", LV_TS_SILVER, 0 }, { "Avg: ACC Temp Sensor0", LV_TS_SILVER, 0 },
	{ "Max: ACC Temp Sensor0", LV_TS_SILVER, 1 },
	{ "ACC Temp Sensor1", LV_TS_GOLD01, 0 }, { "Avg: ACC Temp Sensor1", LV_TS_GOLD01, 0 },
	{ "Max: ACC Temp Sensor1", LV_TS_GOLD01, 1 },
	{ "ACC Temp Sensor2", LV_TS_GOLD23, 0 }, { "Avg: ACC Temp Sensor2", LV_TS_GOLD23, 0 },
	{ "Max: ACC Temp Sensor2", LV_TS_GOLD23, 1 },
	{ "PMU tdev1", LV_TEMP_BATTERY, 0 }, { "PMU tdev2", LV_TEMP_BATTERY, 0 }, { "PMU tdev3", LV_TEMP_BATTERY, 0 },
	{ "PMU tdev4", LV_TEMP_BATTERY, 0 }, { "PMU tdev5", LV_TEMP_BATTERY, 0 }, { "PMU tcal", LV_TEMP_BATTERY, 0 },
	{ "PMU tjunc", LV_TEMP_BATTERY, 0 },
	{ "TG0B", LV_TEMP_BATTERY, 0 }, { "TG0V", LV_TEMP_BATTERY, 0 },    /* gas gauge: TG0B is required (run th1) */
	{ "NAND CH0 temp", LV_TEMP_BATTERY, 0 },                            /* required too (run th2) */
	{ "mic1", LV_TEMP_BATTERY, 2 }, { "mic2", LV_TEMP_BATTERY, 2 },     /* callback sensors: pushed */
};

class SweetHIDTemp : public IOHIDEventService {
	OSDeclareDefaultStructors(SweetHIDTemp);
public:
	const char *fName;
	uint32_t fMask, fId;
	int fMax;
	bool fSeen;
	virtual IOHIDEvent *copyEvent(IOHIDEventType type, IOHIDEvent *matching, IOOptionBits options) APPLE_KEXT_OVERRIDE;
	void push();
protected:
	virtual UInt32 getPrimaryUsagePage() APPLE_KEXT_OVERRIDE { return 0xff00; }    /* kHIDPage_AppleVendor */
	virtual UInt32 getPrimaryUsage() APPLE_KEXT_OVERRIDE { return 5; }             /* temperature sensor */
	virtual UInt32 getProductID() APPLE_KEXT_OVERRIDE { return fId; }
	virtual OSString *getProduct() APPLE_KEXT_OVERRIDE { return OSString::withCString(fName); }
	virtual UInt32 getReportInterval() APPLE_KEXT_OVERRIDE { return 1000000; }     /* us */
};
OSDefineMetaClassAndStructors(SweetHIDTemp, IOHIDEventService);

IOHIDEvent *
SweetHIDTemp::copyEvent(IOHIDEventType type, IOHIDEvent *matching __unused, IOOptionBits options __unused)
{
	int t = 0;
	if (type != kIOHIDEventTypeTemperature) {
		return NULL;
	}
	if (fMask == LV_TEMP_BATTERY) {
		t = sweet_batt_tenths();
	} else if (lv_tsens_read(fMask, fMax == 1, &t) != 0) {
		return NULL;
	}
	if (!fSeen) {
		fSeen = true;
		IOLog("temp hid: '%s' first read: %d.%d C\\n", fName, t / 10, (t < 0 ? -t : t) % 10);
	}
	return IOHIDEvent::temperatureEvent(mach_absolute_time(), (IOFixed)(t * 65536 / 10), 0);
}

/* a callback sensor: one fresh reading to the open clients (thermalmonitord's event callback) */
void
SweetHIDTemp::push()
{
	if (_clients == NULL || _clients->getCount() == 0) {
		return;
	}
	IOHIDEvent *event = copyEvent(kIOHIDEventTypeTemperature, NULL, 0);
	if (event != NULL) {
		dispatchEvent(event);
		event->release();
	}
}

class SweetHIDThermal : public IOService {
	OSDeclareDefaultStructors(SweetHIDThermal);
public:
	virtual bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
private:
	static void tick(OSObject *owner, IOTimerEventSource *sender);
	IOTimerEventSource *fTimer;
	SweetHIDTemp *fPushed[4];
	unsigned fPushCount;
	uint32_t fPushMs;
};
OSDefineMetaClassAndStructors(SweetHIDThermal, IOService);

void
SweetHIDThermal::tick(OSObject *owner, IOTimerEventSource *sender)
{
	SweetHIDThermal *self = (SweetHIDThermal *)owner;
	for (unsigned i = 0; i < self->fPushCount; i++) {
		self->fPushed[i]->push();
	}
	sender->setTimeoutMS(self->fPushMs);
}

bool
SweetHIDThermal::start(IOService *provider)
{
	uint32_t on = 1;
	unsigned n = 0;
	(void)PE_parse_boot_argn("lv_temp_hid", &on, sizeof(on));
	if (!on || !IOService::start(provider)) {
		return false;
	}
	for (unsigned i = 0; i < sizeof(lv_temp_hid_map) / sizeof(lv_temp_hid_map[0]); i++) {
		SweetHIDTemp *s = OSTypeAlloc(SweetHIDTemp);
		if (s == NULL) {
			continue;
		}
		s->fName = lv_temp_hid_map[i].name;
		s->fMask = lv_temp_hid_map[i].mask;
		s->fMax = lv_temp_hid_map[i].max;
		s->fId = 0x100 + i;
		if (s->init() && s->attach(this)) {
			if (s->start(this)) {
				s->registerService();
				n++;
				if (s->fMax == 2 && fPushCount < 4) {
					s->retain();                /* kept while attached: the service is never terminated */
					fPushed[fPushCount++] = s;
				}
			} else {
				s->detach(this);
			}
		}
		s->release();
	}
	fPushMs = 2000;
	(void)PE_parse_boot_argn("lv_temp_push_ms", &fPushMs, sizeof(fPushMs));
	fPushMs = fPushMs < 100 ? 100 : fPushMs;
	if (fPushCount != 0) {
		fTimer = IOTimerEventSource::timerEventSource(this, &SweetHIDThermal::tick);
		if (fTimer != NULL && getWorkLoop() != NULL && getWorkLoop()->addEventSource(fTimer) == kIOReturnSuccess) {
			fTimer->setTimeoutMS(fPushMs);
		}
	}
	registerService();
	IOLog("temp hid: %u sensors for thermalmonitord (lv_temp_hid), %u pushed every %u ms\\n", n, fPushCount, fPushMs);
	return true;
}

/* key: 0 power (side button), 1 volume up, 2 volume down, 3 home */''')])
print('ok')
