r"""lavender: the board's thermistors for iOS's thermal model, and the temperatures the model computes (patch 1365).

The user's report (2026-12-10): a web page "lags badly" after a few minutes of use. The log of that session: from
6.8 minutes on thermalmonitord cut the CPU power target every 5 s (65 W -> 1.1 W in 2.5 minutes: Gold at 1113 MHz,
the GPU at 300 MHz) and did not give it back, though the SoC had cooled to 44-50 C at once.
Its model reads "PMU tdev1-5 / tcal / tjunc" (an iPhone's board thermistors), the gas gauge and the NAND - and
mk_thermalhid.py fed all twelve from the one sensor we had, the battery thermistor. For "PMU tcal" that is wrong
in kind: it is the PMU's calibration resistor, not a thermistor. thermalmonitord expects 51.82 C from it, takes
the difference to what it reads (slowly: a filter of about ten minutes) as the ADC's error and adds it to every
"TP.." board sensor. With the battery's 38-40 C there, the board sensors crept up by 12-14 C over the first ten
minutes of uptime, and the skin temperatures the model computes from them crossed their targets with the phone at
40 C: after half an hour of uptime almost any battery reading held the CPU and GPU at the floor. The same control
caps the backlight and the charger. (Seen in numbers with lv_vtemp_log=1: four computed temperatures that use a
"TP.." sensor ran 2.8-3.0 C above their inputs 161 s after boot, the ones that do not use one stayed exact.)

The phone has what the model expects: six 100k thermistors on PM660's VADC (the stock device tree's vadc@3100:
xo_therm 0x4c, msm_therm 0x4d, emmc_therm 0x4e, pa_therm0 0x4f, backlight_therm 0x50, quiet_therm 0x51) and the
PMIC's die (0x06) - the sensors MIUI's own thermal-engine steers by (msm_therm 44 / 46 / 48 C -> Gold 1958 / 1401 /
1113 MHz, released a couple of degrees lower).

1. LavenderThermal.cpp: the VADC ("HC1", Linux qcom-spmi-adc5.c "rev2"): one conversion = registers 0x42-0x47
   (calibration, decimation, channel, settle time, enable, request), end-of-conversion in 0x08, the code in
   0x50/0x51; 1.875 V over 0x4000 codes; the thermistor table of qcom-vadc-common.c. A round of all seven is made
   when a reading is asked for and the last one is older than a second (nothing runs when nobody asks).
   The 30 s "temp:" line gets a second one: "temp: board: xo .. msm .. emmc .. pa .. backlight .. quiet .. pmic ..
   battery ..". lv_vadc=0: off.
2. SweetHID.cpp: each of the twelve board sensors has a source: 0 the battery thermistor, 1 xo, 2 msm, 3 emmc,
   4 pa, 5 backlight, 6 quiet, 7 the PMIC's die, 8 the calibration resistor's fixed reading (lv_tcal, hundredths
   of a degree, default 5182). lv_temp_map=0x... : four bits a sensor, from the low end tdev1, tdev2, tdev3,
   tdev4, tdev5, tcal, tjunc, TG0B, TG0V, NAND, mic1, mic2; default 0x800000: tcal fixed, the rest the battery.
   A source that does not answer (or reads outside -30..120 C) falls back to the battery.
3. AppleVTempDispatcher (LavenderMetrics.cpp): the service thermalmonitord sends every temperature it computes to
   (545 "Could not send temperature" errors a session without it). lv_vtemp_log=N: every Nth round of them as a
   line "LVVT key temp key temp ..." (default 0: none). lv_vtemp=0: no service.
4. DIAG lv:tempone SENSOR VALUE: one of iOS's sensors (its row in lv_temp_hid_map, 0..32) reads VALUE - 40 degrees
   off (VALUE 0..52), to see what the model makes of each input.

usage: python mk_vadc.py XNU_TREE   (after mk_thermalact.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:60], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(f'{tree}/iokit/Kernel/arm/LavenderThermal.cpp', [(
    '''#include <kern/thread.h>
#include <pexpert/pexpert.h>
''',
    '''#include <kern/thread.h>
#include <kern/clock.h>                         /* (mk_vadc.py) */
#include <IOKit/IOLocks.h>
#include <libkern/OSAtomic.h>
#include <pexpert/pexpert.h>
'''), (
    '''static void
thermal_thread(__unused void *arg, __unused wait_result_t w)
{
''',
    '''/*
 * lavender (mk_vadc.py): the board's thermistors. PM660's VADC ("HC1 USR", peripheral 0x31 of slave 0; Linux
 * qcom-spmi-adc5.c "rev2"), channels and settings from the stock device tree (vadc@3100): 100k NTCs with a 100k
 * pull-up read against the 1.875 V reference, and the PMIC's own die (2 mV a kelvin). A round of all seven is
 * made when a reading is asked for and the last round is older than a second. lv_vadc=0: off.
 */
extern "C" int lv_pmic_byte(int write, unsigned addr, uint8_t *val);   /* bsd/dev/sweet_usb.c: slave << 16 | register */
extern "C" int lv_board_tenths(unsigned which, int *tenths);
extern "C" int sweet_batt_tenths(void);                                /* SweetBattery.cpp */

#define VADC                0x3100u
#define VADC_STATUS1        0x08                /* bit 0 end of conversion, bit 1 request pending */
#define VADC_DIG_PARAM      0x42                /* then FAST_AVG 0x43, CH_SEL 0x44, DELAY 0x45, EN_CTL1 0x46, CONV_REQ 0x47 */
#define VADC_DATA0          0x50
#define VA_COUNT            7
#define VA_DIE              6

static const struct {
	const char *name;
	uint8_t     channel, dig, settle;       /* dig: calibration (1 ratiometric, 2 absolute) << 4 | decimation 1024 << 2 */
} va_chan[VA_COUNT] = {
	{ "xo", 0x4c, 0x18, 2 }, { "msm", 0x4d, 0x18, 2 }, { "emmc", 0x4e, 0x18, 2 }, { "pa", 0x4f, 0x18, 2 },
	{ "backlight", 0x50, 0x18, 2 }, { "quiet", 0x51, 0x18, 2 }, { "pmic", 0x06, 0x28, 0 },
};
/* qcom-vadc-common.c adcmap_100k_104ef_104fb_1875_vref: millivolts across the thermistor, degrees C */
static const struct {
	int16_t mv, c;
} va_map[] = {
	{ 1831, -40 }, { 1814, -35 }, { 1791, -30 }, { 1761, -25 }, { 1723, -20 }, { 1675, -15 }, { 1616, -10 },
	{ 1545, -5 }, { 1463, 0 }, { 1370, 5 }, { 1268, 10 }, { 1160, 15 }, { 1049, 20 }, { 937, 25 }, { 828, 30 },
	{ 726, 35 }, { 630, 40 }, { 544, 45 }, { 467, 50 }, { 399, 55 }, { 340, 60 }, { 290, 65 }, { 247, 70 },
	{ 209, 75 }, { 179, 80 }, { 153, 85 }, { 130, 90 }, { 112, 95 }, { 96, 100 }, { 82, 105 }, { 71, 110 },
	{ 62, 115 }, { 53, 120 }, { 46, 125 },
};
static IOLock *volatile va_lock;
static int va_tenths[VA_COUNT], va_state;      /* state: 0 not tried, 1 works, -1 off */
static uint8_t va_ok[VA_COUNT];
static uint64_t va_abs;
static uint32_t va_bad_rounds;

/* one conversion: 0 and the code, or what failed (-4: the peripheral is not the application CPU's to write) */
static int
va_convert(unsigned i, uint16_t *code)
{
	uint8_t b[6], st = 0, lo = 0, hi = 0;
	for (unsigned k = 0; k < 6; k++) {
		if (lv_pmic_byte(0, VADC + VADC_DIG_PARAM + k, &b[k]) != 0) {
			return -1;
		}
	}
	b[0] = (uint8_t)((b[0] & ~0x7Cu) | va_chan[i].dig);
	b[1] &= (uint8_t)~0x07u;                    /* one sample */
	b[2] = va_chan[i].channel;
	b[3] = (uint8_t)((b[3] & ~0x0Fu) | va_chan[i].settle);
	b[4] |= 0x80;                               /* the ADC on */
	b[5] |= 0x80;                               /* the request */
	for (unsigned k = 0; k < 6; k++) {
		int r = lv_pmic_byte(1, VADC + VADC_DIG_PARAM + k, &b[k]);
		if (r != 0) {
			return r == -4 ? -4 : -2;
		}
	}
	for (int n = 0; n < 50; n++) {
		IOSleep(1);
		if (lv_pmic_byte(0, VADC + VADC_STATUS1, &st) != 0) {
			return -3;
		}
		if ((st & 3) == 1) {
			break;
		}
	}
	if ((st & 3) != 1 || lv_pmic_byte(0, VADC + VADC_DATA0, &lo) != 0 || lv_pmic_byte(0, VADC + VADC_DATA0 + 1, &hi) != 0) {
		return -5;
	}
	*code = (uint16_t)(lo | hi << 8);
	return *code == 0x8000 ? -6 : 0;
}

/* a thermistor's code in tenths of a degree */
static int
va_therm(uint16_t code)
{
	const unsigned n = (unsigned)(sizeof(va_map) / sizeof(va_map[0]));
	int mv10 = (code > 0x7fff ? 0 : (int)code) * 18750 / 16384;     /* tenths of a millivolt: code x 1.875 V / 0x4000 */
	unsigned i = 1;
	if (mv10 >= va_map[0].mv * 10) {
		return va_map[0].c * 10;
	}
	if (mv10 <= va_map[n - 1].mv * 10) {
		return va_map[n - 1].c * 10;
	}
	while (mv10 < va_map[i].mv * 10) {
		i++;                                    /* the first point at or under the reading */
	}
	return va_map[i].c * 10 - (mv10 - va_map[i].mv * 10) * 50 / ((va_map[i - 1].mv - va_map[i].mv) * 10);
}

/* with va_lock held */
static void
va_round(void)
{
	bool any = false;
	if (va_state == 0) {
		uint32_t on = 1;
		(void)PE_parse_boot_argn("lv_vadc", &on, sizeof(on));
		if (on == 0) {
			va_state = -1;
			return;
		}
	}
	for (unsigned i = 0; i < VA_COUNT; i++) {
		uint16_t code = 0;
		int r = va_convert(i, &code);
		va_ok[i] = r == 0;
		if (r == 0) {
			va_tenths[i] = i == VA_DIE ? (int)(((int64_t)code * 1875000 / 16384 / 2 - 273150) / 100) : va_therm(code);
			any = true;
			if (va_state == 0) {
				LOG("vadc: %s (channel %#x): code %#x, %d.%d C", va_chan[i].name, va_chan[i].channel, code, va_tenths[i] / 10,
				    (va_tenths[i] < 0 ? -va_tenths[i] : va_tenths[i]) % 10);
			}
		} else if (va_state == 0 || r == -4) {
			LOG("vadc: %s (channel %#x) not read: %d%s", va_chan[i].name, va_chan[i].channel, r,
			    r == -4 ? " - the PMIC's ADC is not ours to write, off" : "");
			if (r == -4) {
				va_state = -1;
				return;
			}
		}
	}
	va_abs = mach_absolute_time();
	if (any) {
		va_state = 1;
		va_bad_rounds = 0;
	} else if (++va_bad_rounds >= 3) {
		va_state = -1;
		LOG("vadc: three rounds without a reading, off");
	}
}

/* one of the board's sensors (the order of va_chan), tenths of a degree; -1 if it gives no sound reading */
int
lv_board_tenths(unsigned which, int *tenths)
{
	IOLock *l = va_lock;
	uint64_t ns = 0;
	if (which >= VA_COUNT || va_state < 0) {
		return -1;
	}
	if (l == NULL) {
		l = IOLockAlloc();
		if (l == NULL) {
			return -1;
		}
		if (!OSCompareAndSwapPtr(NULL, l, (void *volatile *)&va_lock)) {
			IOLockFree(l);
			l = va_lock;
		}
	}
	IOLockLock(l);
	absolutetime_to_nanoseconds(mach_absolute_time() - va_abs, &ns);
	if (va_abs == 0 || ns > NSEC_PER_SEC) {
		va_round();
	}
	int t = va_tenths[which];
	bool ok = va_state > 0 && va_ok[which] && t > -300 && t < 1200;
	IOLockUnlock(l);
	if (ok) {
		*tenths = t;
	}
	return ok ? 0 : -1;
}

static void
thermal_thread(__unused void *arg, __unused wait_result_t w)
{
'''), (
    '''		IOSleep(period_s * 1000);
''',
    '''		if (va_state >= 0) {
			/* lavender (mk_vadc.py) */
			char bl[VA_COUNT * 20 + 1];
			unsigned bn = 0;
			int bt = sweet_batt_tenths();
			bl[0] = 0;
			for (unsigned i = 0; i < VA_COUNT && bn < sizeof(bl); i++) {
				int t = 0;
				if (lv_board_tenths(i, &t) == 0) {
					bn += (unsigned)snprintf(bl + bn, sizeof(bl) - bn, " %s %d.%d", va_chan[i].name, t / 10, (t < 0 ? -t : t) % 10);
				} else {
					bn += (unsigned)snprintf(bl + bn, sizeof(bl) - bn, " %s -", va_chan[i].name);
				}
			}
			LOG("board:%s battery %d.%d", bl, bt / 10, (bt < 0 ? -bt : bt) % 10);
		}
		IOSleep(period_s * 1000);
''')])

patch(f'{tree}/iokit/Kernel/arm/hid/SweetHID.cpp', [(
    '''extern "C" int sweet_batt_tenths(void);                               /* SweetBattery.cpp */

#define LV_TEMP_BATTERY     0u                  /* mask 0: the battery thermistor */
''',
    '''extern "C" int sweet_batt_tenths(void);                               /* SweetBattery.cpp */
extern "C" int lv_board_tenths(unsigned which, int *tenths);          /* LavenderThermal.cpp (mk_vadc.py) */
extern "C" volatile signed char lv_temp_one[48];                      /* bsd/dev/sweet_usb.c: DIAG lv:tempone */
extern "C" void lv_vtemp_publish(IOService *provider);                /* LavenderMetrics.cpp (mk_vadc.py) */

/*
 * (mk_vadc.py) where each board sensor reads, four bits a sensor from the low end in the table's order (tdev1-5,
 * tcal, tjunc, TG0B, TG0V, NAND, mic1, mic2): 0 the battery thermistor, 1 xo, 2 msm, 3 emmc, 4 pa, 5 backlight,
 * 6 quiet, 7 the PMIC's die, 8 a fixed reading. lv_temp_map=0x...
 *
 * "PMU tcal" is the PMU's calibration resistor: thermalmonitord takes 51.82 C minus its reading (through a slow
 * filter) as the ADC's error and adds it to every "TP.." board sensor. Fed from the battery thermistor it made the
 * board sensors creep up by 12-14 C in ten minutes and the model throttle a cool phone to the floor. So it reads
 * the fixed 51.82 (lv_tcal, hundredths of a degree).
 */
#define LV_TEMP_MAP         0x800000ull
#define LV_TEMP_FIXED       8u
static int lv_tcal_centi = 5182;

#define LV_TEMP_BATTERY     0u                  /* mask 0: the battery thermistor */
'''), (
    '''	uint32_t fMask, fId;
	int fMax;
''',
    '''	uint32_t fMask, fId, fSrc;
	int fMax;
'''), (
    '''	if (fMask == LV_TEMP_BATTERY) {
		t = sweet_batt_tenths();
	} else if (lv_tsens_read(fMask, fMax == 1, &t) != 0) {
		return NULL;
	}
	t += lv_temp_fake * 10;                 /* (mk_thermalact.py: DIAG lv:tempfake) */
	if (!fSeen) {
		fSeen = true;
		IOLog("temp hid: '%s' first read: %d.%d C\\n", fName, t / 10, (t < 0 ? -t : t) % 10);
	}
''',
    '''	if (fMask == LV_TEMP_BATTERY && fSrc == LV_TEMP_FIXED) {
		t = lv_tcal_centi / 10;                 /* (mk_vadc.py) the calibration resistor: not a temperature, no fake */
		cal = lv_tcal_centi % 10;
	} else {
		if (fMask == LV_TEMP_BATTERY) {
			if (fSrc == 0 || lv_board_tenths(fSrc - 1, &t) != 0) {  /* (mk_vadc.py) a board thermistor, else the battery's */
				t = sweet_batt_tenths();
			}
		} else if (lv_tsens_read(fMask, fMax == 1, &t) != 0) {
			return NULL;
		}
		t += lv_temp_fake * 10;                 /* (mk_thermalact.py: DIAG lv:tempfake) */
	}
	t += lv_temp_one[(fId - 0x100) % 48] * 10;      /* (mk_vadc.py: DIAG lv:tempone) */
	if (!fSeen) {
		fSeen = true;
		IOLog("temp hid: '%s' (source %u) first read: %d.%d C\\n", fName, fSrc, t / 10, (t < 0 ? -t : t) % 10);
	}
'''), (
    '''	int t = 0;
	if (type != kIOHIDEventTypeTemperature) {
''',
    '''	int t = 0, cal = 0;                     /* tenths, and (mk_vadc.py) hundredths on top */
	if (type != kIOHIDEventTypeTemperature) {
'''), (
    '''	return IOHIDEvent::temperatureEvent(mach_absolute_time(), (IOFixed)(t * 65536 / 10), 0);
''',
    '''	return IOHIDEvent::temperatureEvent(mach_absolute_time(), (IOFixed)(((t * 10 + cal) * 65536 + 50) / 100), 0);
'''), (
    '''	uint32_t on = 1;
	unsigned n = 0;
	(void)PE_parse_boot_argn("lv_temp_hid", &on, sizeof(on));
''',
    '''	uint32_t on = 1;
	unsigned n = 0, board = 0;
	uint64_t map = LV_TEMP_MAP;             /* (mk_vadc.py) */
	(void)PE_parse_boot_argn("lv_temp_map", &map, sizeof(map));
	(void)PE_parse_boot_argn("lv_tcal", &lv_tcal_centi, sizeof(lv_tcal_centi));
	(void)PE_parse_boot_argn("lv_temp_hid", &on, sizeof(on));
'''), (
    '''		s->fMask = lv_temp_hid_map[i].mask;
''',
    '''		s->fMask = lv_temp_hid_map[i].mask;
		if (s->fMask == LV_TEMP_BATTERY) {
			uint32_t src = (uint32_t)(map >> (4 * board++)) & 0xFu;     /* (mk_vadc.py) */
			s->fSrc = src > LV_TEMP_FIXED ? 0 : src;
		}
'''), (
    '''	lv_therm_act_publish(this);             /* (mk_thermalact.py) */
	registerService();
	IOLog("temp hid: %u sensors for thermalmonitord (lv_temp_hid), %u pushed every %u ms\\n", n, fPushCount, fPushMs);
''',
    '''	lv_therm_act_publish(this);             /* (mk_thermalact.py) */
	lv_vtemp_publish(this);                 /* (mk_vadc.py) */
	registerService();
	IOLog("temp hid: %u sensors for thermalmonitord (lv_temp_hid), %u pushed every %u ms, board sensors' sources %#llx (lv_temp_map)\\n",
	    n, fPushCount, fPushMs, map);
''')])

p = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
s = open(p, newline='').read()
s += '''
/*
 * ---- lavender (mk_vadc.py): AppleVTempDispatcher - thermalmonitord sends every temperature it computes here
 * (one property a call: the sensor's four-letter key, degrees in 16.16). Kept for the log: lv_vtemp_log=N prints
 * every Nth round as "LVVT key temp ...". lv_vtemp=0: no service. ----
 */
class AppleVTempDispatcher : public IOService {
	OSDeclareDefaultStructors(AppleVTempDispatcher);
public:
	virtual IOReturn setProperties(OSObject *properties) APPLE_KEXT_OVERRIDE;
};
OSDefineMetaClassAndStructors(AppleVTempDispatcher, IOService);

extern "C" void lv_vtemp_publish(IOService *provider);

static IOLock *vt_lock;
static char vt_line[400], vt_first[24];
static uint32_t vt_n, vt_rounds, vt_log, vt_said;

IOReturn
AppleVTempDispatcher::setProperties(OSObject *properties)
{
	OSDictionary *d = OSDynamicCast(OSDictionary, properties);
	OSCollectionIterator *it = d != NULL && vt_lock != NULL ? OSCollectionIterator::withCollection(d) : NULL;
	OSObject *o;

	if (it == NULL) {
		return kIOReturnBadArgument;
	}
	IOLockLock(vt_lock);
	while ((o = it->getNextObject()) != NULL) {
		const OSSymbol *key = OSDynamicCast(OSSymbol, o);
		if (key == NULL) {
			continue;
		}
		const char *k = key->getCStringNoCopy();
		OSNumber *num = OSDynamicCast(OSNumber, d->getObject(key));
		if (vt_first[0] == 0) {
			strlcpy(vt_first, k, sizeof(vt_first));
		} else if (strcmp(k, vt_first) == 0 || vt_n > sizeof(vt_line) - 40) {
			if (vt_log != 0 && vt_n != 0 && (vt_rounds++ % vt_log) == 0) {
				IOLog("LVVT%s\\n", vt_line);
			}
			vt_n = 0;
			vt_line[0] = 0;
		}
		if (num == NULL) {
			vt_n += (uint32_t)snprintf(vt_line + vt_n, sizeof(vt_line) - vt_n, " %s ?", k);
			continue;
		}
		int t10 = (int)(((int64_t)(int32_t)num->unsigned32BitValue() * 10) / 65536);
		vt_n += (uint32_t)snprintf(vt_line + vt_n, sizeof(vt_line) - vt_n, " %s %d.%d", k, t10 / 10, (t10 < 0 ? -t10 : t10) % 10);
		if (vt_said < 32) {
			vt_said++;
			IOLog("LVVT first: %s = 0x%llx (%u bits)\\n", k, num->unsigned64BitValue(), (unsigned)num->numberOfBits());
		}
	}
	IOLockUnlock(vt_lock);
	it->release();
	return kIOReturnSuccess;
}

void
lv_vtemp_publish(IOService *provider)
{
	uint32_t on = 1;
	(void)PE_parse_boot_argn("lv_vtemp", &on, sizeof(on));
	(void)PE_parse_boot_argn("lv_vtemp_log", &vt_log, sizeof(vt_log));
	if (on == 0) {
		return;
	}
	vt_lock = IOLockAlloc();
	AppleVTempDispatcher *v = OSTypeAlloc(AppleVTempDispatcher);
	if (v != NULL && v->init()) {
		v->setName("AppleVTempDispatcher");
		if (v->attach(provider)) {
			v->registerService();
		}
	}
	OSSafeReleaseNULL(v);
	IOLog("LV THERMAL: AppleVTempDispatcher for the temperatures thermalmonitord computes (lv_vtemp_log %u)\\n", vt_log);
}
'''
open(p, 'w', newline='').write(s)

patch(f'{tree}/bsd/dev/sweet_usb.c', [(
    '''volatile int lv_temp_fake;              /* lavender (mk_thermalact.py): degrees added to iOS's temperature readings */
''',
    '''volatile int lv_temp_fake;              /* lavender (mk_thermalact.py): degrees added to iOS's temperature readings */
volatile signed char lv_temp_one[48];   /* lavender (mk_vadc.py): the same for one sensor (DIAG lv:tempone) */
'''), (
    '''	} else if (strncmp(cmd, "lv:tempfake ", 12) == 0) {
''',
    '''	} else if (strncmp(cmd, "lv:tempone ", 11) == 0) {
		int v[2] = { -1, -1 };
		if (ud_numbers(cmd + 11, v, 2) == 2 && v[0] < 48 && v[1] <= 52) {
			lv_temp_one[v[0]] = (signed char)(v[1] - 40);
			printf("LV USB: DIAG lv:tempone: iOS's sensor %d reads %d C off (mk_vadc.py)\\n", v[0], v[1] - 40);
		} else {
			printf("LV USB: bad lv:tempone (SENSOR 0..47, VALUE 0..52: VALUE - 40 degrees)\\n");
		}
	} else if (strncmp(cmd, "lv:tempfake ", 12) == 0) {
''')])
print('ok')
