"""lavender: thermalmonitord's limits reach the clocks (patch 1349).

thermalmonitord has its sensors (mk_thermalhid.py) and decides how far the CPU and the GPU may go, but the
services it writes the decision to did not exist ("Could not find CLPC service", "Could not find PMGR
service"), so only the kernel's own guard (85 C on the chip, mk_thermalguard.py) ever slowed anything down.

What it writes (its MitigationController, read from the binary; the D22 plan uses the package keys):
  AppleCLPC        `pkg-avg-therm-power-target, `pkg-hip-power-target, `pkg-low-power-target (and CPUPowerTarget):
                   watts, 8.24 fixed point; 0x41000000 (65 W) = no limit. With every sensor 12 C warmer the
                   thermal one went 3.4 -> 2.8 -> 2.4 -> 1.1 -> 0.75 -> 0.44 W, one step every 5 s
  IOAcceleratorES  { SetMaxGPUAbsolutePower = true, AbsoluteTarget = mW }: 65000 = no limit, then 4438, 3781,
                   3178, 1918, 931, 548, 0
  ApplePMGR        AppleARMPerformanceControllerDVDFactor1-slowloop / -hip / -upo / -lpm (the older way):
                   a share of full CPU performance, 16.16 fixed point (0x10000 = all of it)

New: services AppleCLPC and ApplePMGR (children of SweetHIDThermal), and setProperties on the IOAcceleratorES
that SweetFramebuffer publishes. The smallest package target becomes a second cap for the Gold governor, next to
the guard's: the highest step whose cost (clock x voltage squared, 27..100 % of lv_therm_ref_mw = 3500 mW) fits
into it; a GPU target under lv_therm_gpu_mw (3000) holds the GPU at 300 MHz like the guard does.
  lv_therm_ios   1 follow (default), 2 publish and log only, 0 no services (as before)
Lines "LVTH service: key a -> b mW" on every change, "LV THERMAL: iOS limit ..." when the cap moves.

Far above its limits (every sensor 25 C warmer) thermalmonitord puts the system to sleep (IOCPUSleepKernel);
the phone has no system sleep and panics there ("CPU halt/suspend is not implemented"), then restarts into
fastboot (mk_rbfastboot.py).

DIAG "lv:tempfake N": every temperature iOS reads is N degrees higher (0..80; the kernel's guard sees the real
ones) - the way to watch thermalmonitord's limits without heating the phone.

usage: python mk_thermalact.py XNU_TREE   (after mk_rbfastboot.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


p = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(p, [(
    '''#include <IOKit/IOLocks.h>
''',
    '''#include <IOKit/IOLocks.h>
#include <IOKit/IOService.h>                    /* (mk_thermalact.py) */
'''), (
    '''static volatile uint32_t gold_cap = GOLD_L_MAX; /* the thermal guard's limit */
''',
    '''static volatile uint32_t gold_cap = GOLD_L_MAX; /* the thermal guard's limit */
static volatile uint32_t gold_cap_ios = GOLD_L_MAX;     /* thermalmonitord's limit (mk_thermalact.py) */
'''), (
    '''	if (cd_running && cd_cur < cd_max && cd_cur < gold_cap) {''',
    '''	if (cd_running && cd_cur < cd_max && cd_cur < gold_cap && cd_cur < gold_cap_ios) {'''), (
    '''		uint32_t limit = cd_max < gold_cap ? cd_max : gold_cap, want = cd_cur;
''',
    '''		uint32_t limit = cd_max < gold_cap ? cd_max : gold_cap, want = cd_cur;
		if (gold_cap_ios < limit) {
			limit = gold_cap_ios;                   /* (mk_thermalact.py) */
		}
''')])

s = open(p, newline='').read()
s += '''
/* ---- lavender (mk_thermalact.py): the services thermalmonitord writes its limits to ---- */

class LVThermAct : public IOService {
	OSDeclareDefaultStructors(LVThermAct);
public:
	virtual IOReturn setProperties(OSObject *properties) APPLE_KEXT_OVERRIDE;
};
class AppleCLPC : public LVThermAct {
	OSDeclareDefaultStructors(AppleCLPC);
};
class ApplePMGR : public LVThermAct {
	OSDeclareDefaultStructors(ApplePMGR);
};
OSDefineMetaClassAndStructors(LVThermAct, IOService);
OSDefineMetaClassAndStructors(AppleCLPC, LVThermAct);
OSDefineMetaClassAndStructors(ApplePMGR, LVThermAct);

extern "C" volatile uint32_t lv_gpu_ios_hot;    /* TopazRpm.cpp: 1 = hold 300 MHz */
extern "C" IOReturn lv_therm_act_props(const char *svc, OSObject *properties);
extern "C" void lv_therm_act_publish(IOService *provider);

#define TA_DVD_KEY      "AppleARMPerformanceControllerDVDFactor1-"
#define TA_KEYS         8
static IOLock *ta_lock;
static uint32_t ta_mode = 1, ta_ref_mw = 3500, ta_gpu_min_mw = 3000;
static uint32_t ta_dvd[4] = { 0x10000, 0x10000, 0x10000, 0x10000 };
static struct {
	char     key[48];
	uint32_t mw;
} ta_pkg[TA_KEYS];                      /* every "...power-target" key of AppleCLPC, the last value of each */
static uint32_t ta_gpu_mw = 0xffffffffu, ta_cap = GOLD_L_MAX, ta_other;
/* what a Gold step costs, percent of the top one (clock x voltage squared), same order as cd_step */
static const uint8_t ta_cost[] = { 27, 41, 61, 76, 94, 100 };

/* with ta_lock held */
static void
ta_apply(void)
{
	uint32_t f = 0x10000, mw = 0xffffffffu, cap = cd_step[0];

	for (unsigned i = 0; i < 4; i++) {
		f = ta_dvd[i] < f ? ta_dvd[i] : f;
	}
	for (unsigned i = 0; i < TA_KEYS && ta_pkg[i].key[0] != 0; i++) {
		mw = ta_pkg[i].mw < mw ? ta_pkg[i].mw : mw;
	}
	uint32_t l = (uint32_t)(((uint64_t)GOLD_L_MAX * f) >> 16);
	for (unsigned i = 0; i < sizeof(cd_step); i++) {
		if (cd_step[i] <= l && (uint64_t)ta_ref_mw * ta_cost[i] <= (uint64_t)mw * 100) {
			cap = cd_step[i];
		}
	}
	if (cap != ta_cap) {
		IOLog("LV THERMAL: iOS limit (CPU share %u %%, package %u mW): Gold cap L %u -> %u (%u MHz)%s\\n", (f * 100) >> 16,
		    mw > 99999 ? 99999 : mw, ta_cap, cap, cap * 192 / 10, ta_mode == 1 ? "" : " - not followed (lv_therm_ios)");
		ta_cap = cap;
		if (ta_mode == 1) {
			gold_cap_ios = cap;
		}
	}
	uint32_t hot = ta_gpu_mw < ta_gpu_min_mw;
	static uint32_t was_hot;
	if (hot != was_hot) {
		IOLog("LV THERMAL: iOS GPU target %u mW (the line %u): %s%s\\n", ta_gpu_mw, ta_gpu_min_mw,
		    hot ? "GPU held at 300 MHz" : "GPU free again", ta_mode == 1 ? "" : " - not followed (lv_therm_ios)");
		was_hot = hot;
		if (ta_mode == 1) {
			lv_gpu_ios_hot = hot;
		}
	}
}

/* with ta_lock held */
static void
ta_one(const char *svc, const char *key, bool num, uint64_t v)
{
	static const char *const dvd[4] = { "slowloop", "hip", "upo", "lpm" };
	const size_t dl = sizeof(TA_DVD_KEY) - 1;

	if (num && strncmp(key, TA_DVD_KEY, dl) == 0) {
		for (unsigned i = 0; i < 4; i++) {
			if (strcmp(key + dl, dvd[i]) == 0) {
				uint32_t f = v > 0x10000 ? 0x10000 : (uint32_t)v;
				if (f != ta_dvd[i]) {
					IOLog("LVTH %s: CPU share (%s) %u -> %u %%\\n", svc, dvd[i], (ta_dvd[i] * 100) >> 16, (f * 100) >> 16);
					ta_dvd[i] = f;
				}
				return;
			}
		}
	}
	if (num && (strnstr(key, "power-target", strlen(key)) != NULL || strcmp(key, "CPUPowerTarget") == 0)) {
		/* watts, 8.24 fixed point (0x41000000 = 65 W: no limit) */
		uint32_t mw = (uint32_t)((v * 1000) >> 24);
		for (unsigned i = 0; i < TA_KEYS; i++) {
			if (ta_pkg[i].key[0] == 0) {
				strlcpy(ta_pkg[i].key, key, sizeof(ta_pkg[i].key));
				ta_pkg[i].mw = 0xffffffffu;
			}
			if (strcmp(ta_pkg[i].key, key) == 0) {
				if (ta_pkg[i].mw != mw) {
					IOLog("LVTH %s: %s %d -> %u mW\\n", svc, key, (int)ta_pkg[i].mw, mw);
					ta_pkg[i].mw = mw;
				}
				return;
			}
		}
	}
	if (num && strcmp(key, "AbsoluteTarget") == 0) {
		uint32_t mw = (uint32_t)v;
		if (mw != ta_gpu_mw) {
			IOLog("LVTH %s: GPU power target %d -> %u mW\\n", svc, (int)ta_gpu_mw, mw);
			ta_gpu_mw = mw;
		}
		return;
	}
	if (strcmp(key, "SetMaxGPUAbsolutePower") != 0 && ta_other < 60) {
		ta_other++;
		IOLog("LVTH %s: %s = %llu (0x%llx)%s\\n", svc, key, v, v, num ? "" : " - not a number");
	}
}

IOReturn
lv_therm_act_props(const char *svc, OSObject *properties)
{
	OSDictionary *d = OSDynamicCast(OSDictionary, properties);
	OSCollectionIterator *it = d != NULL && ta_lock != NULL ? OSCollectionIterator::withCollection(d) : NULL;
	OSObject *o;

	if (it == NULL) {
		return kIOReturnBadArgument;
	}
	IOLockLock(ta_lock);
	while ((o = it->getNextObject()) != NULL) {
		const OSSymbol *key = OSDynamicCast(OSSymbol, o);
		if (key == NULL) {
			continue;
		}
		OSNumber *n = OSDynamicCast(OSNumber, d->getObject(key));
		ta_one(svc, key->getCStringNoCopy(), n != NULL, n != NULL ? n->unsigned64BitValue() : 0);
	}
	ta_apply();
	IOLockUnlock(ta_lock);
	it->release();
	return kIOReturnSuccess;
}

IOReturn
LVThermAct::setProperties(OSObject *properties)
{
	return lv_therm_act_props(getName(), properties);
}

void
lv_therm_act_publish(IOService *provider)
{
	(void)PE_parse_boot_argn("lv_therm_ios", &ta_mode, sizeof(ta_mode));
	(void)PE_parse_boot_argn("lv_therm_ref_mw", &ta_ref_mw, sizeof(ta_ref_mw));
	(void)PE_parse_boot_argn("lv_therm_gpu_mw", &ta_gpu_min_mw, sizeof(ta_gpu_min_mw));
	if (ta_mode == 0) {
		return;
	}
	ta_lock = IOLockAlloc();
	LVThermAct *a[2] = { OSTypeAlloc(AppleCLPC), OSTypeAlloc(ApplePMGR) };
	static const char *const name[2] = { "AppleCLPC", "ApplePMGR" };
	for (unsigned i = 0; i < 2; i++) {
		if (a[i] != NULL && a[i]->init()) {
			a[i]->setName(name[i]);
			if (a[i]->attach(provider)) {
				a[i]->registerService();
			}
		}
		OSSafeReleaseNULL(a[i]);
	}
	IOLog("LV THERMAL: AppleCLPC and ApplePMGR for thermalmonitord's limits: %s (lv_therm_ios %u)\\n",
	    ta_mode == 1 ? "followed" : "logged only", ta_mode);
}
'''
open(p, 'w', newline='\n').write(s)

patch(f'{tree}/iokit/Kernel/arm/TopazRpm.cpp', [(
    '''volatile uint32_t lv_gpu_hot;
''',
    '''volatile uint32_t lv_gpu_hot;
extern "C" volatile uint32_t lv_gpu_ios_hot;    /* LavenderMetrics (mk_thermalact.py): thermalmonitord's GPU limit */
volatile uint32_t lv_gpu_ios_hot;
'''), (
    '''			if (lv_gpu_hot || scr_off) {''',
    '''			if (lv_gpu_hot || lv_gpu_ios_hot || scr_off) {''')])

patch(f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp', [(
    '''class IOAcceleratorES : public IOService {
	OSDeclareDefaultStructors(IOAcceleratorES);
};
''',
    '''extern "C" IOReturn lv_therm_act_props(const char *svc, OSObject *properties);     /* (mk_thermalact.py) */

class IOAcceleratorES : public IOService {
	OSDeclareDefaultStructors(IOAcceleratorES);
public:
	/* lavender (mk_thermalact.py): thermalmonitord's GPU power target */
	virtual IOReturn
	setProperties(OSObject *properties) APPLE_KEXT_OVERRIDE
	{
		return lv_therm_act_props("IOAcceleratorES", properties);
	}
};
''')])

patch(f'{tree}/iokit/Kernel/arm/hid/SweetHID.cpp', [(
    '''	} else if (lv_tsens_read(fMask, fMax == 1, &t) != 0) {
		return NULL;
	}
''',
    '''	} else if (lv_tsens_read(fMask, fMax == 1, &t) != 0) {
		return NULL;
	}
	t += lv_temp_fake * 10;                 /* (mk_thermalact.py: DIAG lv:tempfake) */
'''), (
    '''OSDefineMetaClassAndStructors(SweetHIDTemp, IOHIDEventService);
''',
    '''OSDefineMetaClassAndStructors(SweetHIDTemp, IOHIDEventService);

extern "C" volatile int lv_temp_fake;           /* bsd/dev/sweet_usb.c (mk_thermalact.py) */
extern "C" void lv_therm_act_publish(IOService *provider);     /* LavenderMetrics.cpp */
'''), (
    '''	registerService();
	IOLog("temp hid: %u sensors for thermalmonitord''',
    '''	lv_therm_act_publish(this);             /* (mk_thermalact.py) */
	registerService();
	IOLog("temp hid: %u sensors for thermalmonitord''')])

patch(f'{tree}/bsd/dev/sweet_usb.c', [(
    '''	} else if (strncmp(cmd, "lv:wait ", 8) == 0 && cmd[8] != 0) {''',
    '''	} else if (strncmp(cmd, "lv:tempfake ", 12) == 0) {
		int t = -1;
		if (ud_numbers(cmd + 12, &t, 1) == 1 && t >= 0 && t <= 80) {
			lv_temp_fake = t;
			printf("LV USB: DIAG lv:tempfake: every temperature iOS reads is %d C higher (mk_thermalact.py)\\n", t);
		} else {
			printf("LV USB: bad lv:tempfake (0..80)\\n");
		}
	} else if (strncmp(cmd, "lv:wait ", 8) == 0 && cmd[8] != 0) {'''), (
    '''/* lavender (mk_lvchg.py): the charging input on or off; off comes back by itself after a while */''',
    '''volatile int lv_temp_fake;              /* lavender (mk_thermalact.py): degrees added to iOS's temperature readings */

/* lavender (mk_lvchg.py): the charging input on or off; off comes back by itself after a while */''')])
print('mk_thermalact: ok')
