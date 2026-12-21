"""lavender: the clocks step down while the battery sags (patch 1563).

An old cell has a high inner resistance: under the camera's ~1 A the PM660 gauge's VBATT fell from 3.7 V at rest
to 2.45-2.5 V, and twice the phone went dark a few seconds after the shutter (2026-12-21, no stall dump: the
supply was gone). iPhones with a worn battery do the same thing in iOS's performance management: the peak
power is held down so that the voltage stays above the cut-off.

Every second the metrics thread reads VBATT and IBATT (the registers of mk_battery.py, only read). While the
battery gives current and VBATT is under lv_vbat_lo (2900 mV) the GPU is held at 300 MHz (first second), then
the Gold cap goes one stock step down each second (115, 112, 102, 91, 73, 58). At or above lv_vbat_hi
(3300 mV) for 10 s the cap goes one step back up; with the cap at the top the GPU hold ends. Lines
"LV BATTERY: ...". lv_vbat_lo=0: no guard.

usage: python mk_vbatguard.py XNU_TREE   (after mk_vbattfix.py and mk_thermalact.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp', [(
    '''static volatile uint32_t gold_cap_ios = GOLD_L_MAX;     /* thermalmonitord's limit (mk_thermalact.py) */
''',
    '''static volatile uint32_t gold_cap_ios = GOLD_L_MAX;     /* thermalmonitord's limit (mk_thermalact.py) */
static volatile uint32_t gold_cap_bat = GOLD_L_MAX;     /* the battery guard's limit (mk_vbatguard.py) */
'''), (
    '''	if (cd_running && cd_cur < cd_max && cd_cur < gold_cap && cd_cur < gold_cap_ios) {''',
    '''	if (cd_running && cd_cur < cd_max && cd_cur < gold_cap && cd_cur < gold_cap_ios && cd_cur < gold_cap_bat) {'''), (
    '''			limit = gold_cap_ios;                   /* (mk_thermalact.py) */
		}
''',
    '''			limit = gold_cap_ios;                   /* (mk_thermalact.py) */
		}
		if (gold_cap_bat < limit) {
			limit = gold_cap_bat;                   /* (mk_vbatguard.py) */
		}
'''), (
    '''static void
metrics_thread(__unused void *arg, __unused wait_result_t w)
{''',
    '''/* ---- the clocks step down while the battery sags (xnu/src/mk_vbatguard.py) ---- */

static uint32_t vbat_lo = 2900, vbat_hi = 3300;
extern "C" volatile uint32_t lv_gpu_bat;        /* TopazRpm.cpp: 1 = hold 300 MHz */

static void
vbat_guard(void)
{
	static const uint8_t step[] = { 58, 73, 91, 102, 112, 115 };
	static uint32_t ok_s;
	uint8_t b[4] = { 0, 0, 0, 0 };
	int bad = 0;

	if (vbat_lo == 0) {
		return;
	}
	for (unsigned i = 0; i < 4; i++) {
		bad |= lv_pmic_byte(0, FG_VBATT + i, &b[i]);
	}
	if (bad != 0) {
		return;
	}
	int mv = (int)((uint32_t)(uint16_t)(b[0] | (b[1] << 8)) * 12207 / 100000);   /* 122.07 uV a step */
	int ma = (int)((int64_t)(int16_t)(b[2] | (b[3] << 8)) * 488281 / 1000000);    /* + = out of the battery */
	uint32_t cap = gold_cap_bat;

	if (mv > 1000 && mv < (int)vbat_lo && ma > 0) {
		ok_s = 0;
		if (!lv_gpu_bat) {
			lv_gpu_bat = 1;
			IOLog("LV BATTERY: %d mV at %d mA, under %u: GPU held at 300 MHz\\n", mv, ma, vbat_lo);
			return;
		}
		for (int i = (int)sizeof(step) - 1; i >= 0; i--) {
			if (step[i] < cap) {
				IOLog("LV BATTERY: %d mV at %d mA, under %u: Gold cap L %u -> %u (%u MHz)\\n", mv, ma, vbat_lo, cap,
				    step[i], step[i] * 192 / 10);
				gold_cap_bat = step[i];
				break;
			}
		}
	} else if (mv >= (int)vbat_hi && (lv_gpu_bat || cap < GOLD_L_MAX)) {
		if (++ok_s < 10) {
			return;
		}
		ok_s = 0;
		if (cap >= GOLD_L_MAX) {
			lv_gpu_bat = 0;
			IOLog("LV BATTERY: %d mV, over %u for 10 s: GPU free again\\n", mv, vbat_hi);
			return;
		}
		for (unsigned i = 0; i < sizeof(step); i++) {
			if (step[i] > cap) {
				IOLog("LV BATTERY: %d mV, over %u for 10 s: Gold cap L %u -> %u (%u MHz)\\n", mv, vbat_hi, cap, step[i],
				    step[i] * 192 / 10);
				gold_cap_bat = step[i];
				break;
			}
		}
	} else {
		ok_s = 0;
	}
}

static void
metrics_thread(__unused void *arg, __unused wait_result_t w)
{'''), (
    '''		thermal_guard(max);
''',
    '''		thermal_guard(max);
		vbat_guard();                           /* (mk_vbatguard.py) */
'''), (
    '''	(void)PE_parse_boot_argn("lv_therm_hi", &therm_hi, sizeof(therm_hi));
''',
    '''	(void)PE_parse_boot_argn("lv_therm_hi", &therm_hi, sizeof(therm_hi));
	(void)PE_parse_boot_argn("lv_vbat_lo", &vbat_lo, sizeof(vbat_lo));     /* (mk_vbatguard.py) */
	(void)PE_parse_boot_argn("lv_vbat_hi", &vbat_hi, sizeof(vbat_hi));
'''),
])

patch(f'{tree}/iokit/Kernel/arm/TopazRpm.cpp', [(
    '''extern "C" volatile uint32_t lv_gpu_ios_hot;    /* LavenderMetrics (mk_thermalact.py): thermalmonitord's GPU limit */
volatile uint32_t lv_gpu_ios_hot;
''',
    '''extern "C" volatile uint32_t lv_gpu_ios_hot;    /* LavenderMetrics (mk_thermalact.py): thermalmonitord's GPU limit */
volatile uint32_t lv_gpu_ios_hot;
extern "C" volatile uint32_t lv_gpu_bat;        /* LavenderMetrics (mk_vbatguard.py): the battery sags, hold 300 */
volatile uint32_t lv_gpu_bat;
'''), (
    '''				if (wake_hi && !high && !lv_gpu_hot && !lv_gpu_ios_hot) {''',
    '''				if (wake_hi && !high && !lv_gpu_hot && !lv_gpu_ios_hot && !lv_gpu_bat) {'''), (
    '''			if (lv_gpu_hot || lv_gpu_ios_hot || scr_off) {''',
    '''			if (lv_gpu_hot || lv_gpu_ios_hot || lv_gpu_bat || scr_off) {'''),
])
