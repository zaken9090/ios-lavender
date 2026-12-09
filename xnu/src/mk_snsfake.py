"""lavender: DIAG - stand-in sensor readings from the host (patch 1351).

The sensors reach iOS (mk_snshid.py), but what iOS does with them (auto-brightness, rotation, the screen
going dark at the ear) could only be seen with a hand on the phone. "lv:snsfake KIND VALUE" replaces what the
next samples of one sensor say, on their way from SMGR to the HID services:

  lv:snsfake 1 LUX      ambient light, lux
  lv:snsfake 2 N        gravity for orientation N: 101 portrait, 102 upside down, 103 landscape (top to the
                        left), 104 landscape (top to the right), 105 face up, 106 face down
  lv:snsfake 3 N        proximity: 1 near, 2 far
  lv:snsfake 0 0        every sensor real again

Only samples that arrive are changed (a sensor nobody opened stays silent).

usage: python mk_snsfake.py XNU_TREE   (after mk_blankswap.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(f'{tree}/iokit/Kernel/arm/hid/SweetHID.cpp', [(
    '''/* Q16 sample from SMGR (Android frame) -> HID events; called on the TopazAudio thread */
extern "C" void
lv_sns_sample(unsigned kind, int32_t x, int32_t y, int32_t z)
{
	uint64_t ts = mach_absolute_time();
	SweetHIDSensor *s = kind < LVS_N ? lv_sns_svc[kind] : NULL;
''',
    '''extern "C" volatile int lv_sns_fake[4];         /* bsd/dev/sweet_usb.c (mk_snsfake.py): [0] unused, light, orientation, proximity */

/* Q16 sample from SMGR (Android frame) -> HID events; called on the TopazAudio thread */
extern "C" void
lv_sns_sample(unsigned kind, int32_t x, int32_t y, int32_t z)
{
	uint64_t ts = mach_absolute_time();
	SweetHIDSensor *s = kind < LVS_N ? lv_sns_svc[kind] : NULL;

	/* lavender (mk_snsfake.py): DIAG lv:snsfake, a value + 1 (0 = the real reading) */
	if (kind == LVS_LIGHT && lv_sns_fake[1] != 0) {
		x = (lv_sns_fake[1] - 1) << 16;
	} else if (kind == LVS_ACCEL && lv_sns_fake[2] != 0) {
		const int32_t g = 642689;               /* 9.80665 m/s2, Q16 */
		int o = lv_sns_fake[2] - 1;
		x = o == 103 ? g : o == 104 ? -g : 0;      /* Android frame: +g on x = the left side down */
		y = o == 101 ? g : o == 102 ? -g : 0;
		z = o == 105 ? g : o == 106 ? -g : 0;
	} else if (kind == LVS_PROX && lv_sns_fake[3] != 0) {
		x = lv_sns_fake[3] - 1 == 1;
		y = x != 0 ? 0 : 5 << 16;
	}
''')])

patch(f'{tree}/bsd/dev/sweet_usb.c', [(
    '''	} else if (strncmp(cmd, "lv:tempfake ", 12) == 0) {''',
    '''	} else if (strncmp(cmd, "lv:snsfake ", 11) == 0) {
		int v[2] = { -1, -1 };          /* lavender (mk_snsfake.py) */
		if (ud_numbers(cmd + 11, v, 2) == 2 && v[0] == 0) {
			lv_sns_fake[1] = lv_sns_fake[2] = lv_sns_fake[3] = 0;
			printf("LV USB: DIAG lv:snsfake: every sensor says what it measures\\n");
		} else if (v[0] >= 1 && v[0] <= 3 && v[1] >= 0 && v[1] <= 100000 &&
		    (v[0] != 2 || (v[1] >= 101 && v[1] <= 106)) && (v[0] != 3 || v[1] == 1 || v[1] == 2)) {
			lv_sns_fake[v[0]] = v[1] + 1;
			printf("LV USB: DIAG lv:snsfake: %s now says %d (mk_snsfake.py)\\n",
			    v[0] == 1 ? "the light sensor (lux)" : v[0] == 2 ? "gravity (orientation)" : "proximity (1 near, 2 far)", v[1]);
		} else {
			printf("LV USB: lv:snsfake KIND VALUE (1 lux, 2 orientation 101-106, 3 proximity 1 near / 2 far, 0 0 off)\\n");
		}
	} else if (strncmp(cmd, "lv:tempfake ", 12) == 0) {'''), (
    '''volatile int lv_temp_fake;              /* lavender (mk_thermalact.py): degrees added to iOS's temperature readings */
''',
    '''volatile int lv_temp_fake;              /* lavender (mk_thermalact.py): degrees added to iOS's temperature readings */
volatile int lv_sns_fake[4];            /* lavender (mk_snsfake.py): value + 1 for light, orientation, proximity */
''')])
print('mk_snsfake: ok')
