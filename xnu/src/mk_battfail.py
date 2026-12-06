"""lavender: why the fuel gauge read fails, and no jump back to the fake 100 % (patch 1285).

SweetBattery polls the PM660 gauge every 10 s (pollLavender). A failed poll was silent and published the static
fallback (100 %, 4200 mV, 25 C, "FALLBACK"): run btB2 went 94 % measured at 98 s -> 100 % FALLBACK at 108 s,
runs th1-th3 never measured at all, so iOS (and thermalmonitord's battery sensors) saw made-up values.
Run bf1 (with the reason logged): every poll "implausible -3638 mV": the battery voltage register was read as a
SIGNED 16-bit value. One step is 122.07 uV, so anything above 4.0 V (lavender charges to 4.4 V; a phone on the
cable sits there) wrapped negative and the poll was thrown away. It is unsigned now.
Also:
  - each failure says why, once per new reason: "gauge read failed: spmi register 0xADDR error E" or
    "implausible: mV, K/4", with the count; the first good poll after failures says how many there were;
  - after a good sample, failed polls keep the last measured values (nothing published) for lv_batt_hold polls
    (30 = 5 min); only then the fallback comes back.

usage: python mk_battfail.py XNU_TREE   (after mk_thermalhid.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/SweetBattery.cpp', [(
    '''/* lavender (mk_battery.py): the PM660 fuel gauge and charger, read only */
bool
SweetBattery::pollLavender(void)
{''',
    '''/* lavender (mk_battfail.py): a failed gauge poll, logged once per new reason; kind 0 = a good poll */
static unsigned lv_batt_fails, lv_batt_fails_total;
static void
lv_batt_fail(int kind, int a, int b)
{
	static int last_kind = 0, last_a = -1;
	if (kind == 0) {
		if (lv_batt_fails != 0) {
			IOLog("SWEET BATTERY: gauge read again after %u failed polls (%u in all)\\n", lv_batt_fails, lv_batt_fails_total);
		}
		lv_batt_fails = 0;
		last_kind = 0;
		last_a = -1;
		return;
	}
	lv_batt_fails++;
	lv_batt_fails_total++;
	if (kind != last_kind || a != last_a) {
		if (kind == 1) {
			IOLog("SWEET BATTERY: gauge read failed: spmi register %#x error %d (%u failures in all)\\n", a, b,
			    lv_batt_fails_total);
		} else {
			IOLog("SWEET BATTERY: gauge read failed: implausible %d mV, K/4 %d (%u failures in all)\\n", a, b,
			    lv_batt_fails_total);
		}
		last_kind = kind;
		last_a = a;
	}
}

/* lavender (mk_battery.py): the PM660 fuel gauge and charger, read only */
bool
SweetBattery::pollLavender(void)
{'''), (
    '''		if (lv_pmic_byte(0, at[i], &v[i]) != 0) {
			return false;
		}''',
    '''		int r = lv_pmic_byte(0, at[i], &v[i]);
		if (r != 0) {
			lv_batt_fail(1, (int)at[i], r);
			return false;
		}'''), (
    '''	int mv = (int)(int16_t)(v[3] | (v[4] << 8)) * 12207 / 100000;''',
    '''	int mv = (int)((uint32_t)(uint16_t)(v[3] | (v[4] << 8)) * 12207u / 100000u);    /* unsigned: 4.0-4.4 V (bf1) */'''), (
    '''	if (mv < 2800 || mv > 4600 || kelvin4 == 0) {
		return false;                   /* (a gauge not running yet: not 0 %) */
	}''',
    '''	if (mv < 2800 || mv > 4600 || kelvin4 == 0) {
		lv_batt_fail(2, mv, kelvin4);
		return false;                   /* (a gauge not running yet: not 0 %) */
	}
	lv_batt_fail(0, 0, 0);'''), (
    '''	if (fLavender && pollLavender()) {
		return;
	}
	if (fLavender) {''',
    '''	static bool good;                       /* lavender (mk_battfail.py) */
	if (fLavender && pollLavender()) {
		good = true;
		return;
	}
	if (fLavender) {
		uint32_t hold = 30;
		(void)PE_parse_boot_argn("lv_batt_hold", &hold, sizeof(hold));
		if (good && lv_batt_fails <= hold) {
			return;                         /* the last measured values stay published */
		}''')])
print('ok')
