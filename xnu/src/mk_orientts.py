"""lavender: the orientation event carries the sensor time locationd asks for (patch 1352).

The interface never rotated: with gravity turned to landscape (lv:snsfake 2 103, run sn1210b) the orientation
service sent 103 and Safari stayed upright. locationd's CLOrientationNotifier::onIohidEvent takes the sensor
time of an orientation event from its first child (sensorTimeFromHidChildEvent: a vendor-defined event, usage
page 0xff15, usage 2, eight bytes of data) and drops every event whose time is not later than the last one
("Skipping stale orientation"). Our events had no child: time 0, never later than the 0 it starts with.

Now every orientation event has that child, with mach_absolute_time as the sensor time (run sn1210d: Safari
turns to landscape and back).

Seen in the same run: with the phone at rest the orientation went 104 -> 101 -> 104 within four seconds while
Safari started (locationd changes the accelerometer's rate there): single odd samples. A new orientation now
counts after lv_orient_n (4) samples in a row and lv_orient_ms (250) ms; the log line shows the gravity.

The user, phone in hand: it rotates, but the calibration is wrong. Two things in the rule that turns gravity into
an orientation: (1) landscape left and right were swapped - iOS's x is -1 g with the left side down, which is
landscape left (103, the top to the left), and the rule said 104; (2) an axis had to carry 0.7 g, so a phone held
at a normal reading angle (leaning back more than 45 degrees) counted as lying flat and never turned. Now: flat
only when z carries 0.90 g (within ~25 degrees of lying down), otherwise the side that points down in the
screen's plane decides (x against y, 3:2, at least 0.35 g), and between the two the last answer stays.

And the frame itself was wrong (the user: the phone stands on its side on a stand, leaning back a little, and
iOS shows portrait; run sn1210e: gravity 0 / -0.95 / +0.34 g there). SMGR reports in its own frame - x up the
screen, y to its right, z into the screen - and the Android HAL turns that into Android's (x = y, y = x, z = -z)
before anybody sees it; mk_snshid.py took SMGR's numbers for Android's. The same swap now happens here for the
accelerometer, the gyroscope and the compass, ahead of everything else.

usage: python mk_orientts.py XNU_TREE   (after mk_snsfake.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/hid/SweetHID.cpp'
s = open(path, newline='').read()
old = '''			if (now != o->fOrient) {
				o->fOrient = now;
				IOHIDEvent *e = IOHIDEvent::orientationEvent(ts, kIOHIDOrientationTypeCMUsage);
				if (e != NULL) {
					e->setIntegerValue(kIOHIDEventFieldOrientationDeviceOrientationUsage, (SInt32)now);
				}
				IOLog("sns hid: orientation %u\\n", now);
				o->post(e);
			}
'''
new = '''			/* lavender (mk_orientts.py): a new orientation counts once it has held for a while */
			static uint32_t cand, cand_n, need_n = 4, need_ms = 250, args;
			static uint64_t cand_t0;
			if (!args) {
				args = 1;
				(void)PE_parse_boot_argn("lv_orient_n", &need_n, sizeof(need_n));
				(void)PE_parse_boot_argn("lv_orient_ms", &need_ms, sizeof(need_ms));
			}
			if (now == o->fOrient) {
				cand = 0;
			} else {
				uint64_t held = 0;
				if (now != cand) {
					cand = now;
					cand_n = 0;
					cand_t0 = ts;
				}
				cand_n++;
				absolutetime_to_nanoseconds(ts - cand_t0, &held);
				if (cand_n < need_n || held < (uint64_t)need_ms * NSEC_PER_MSEC) {
					now = o->fOrient;
				}
			}
			if (now != o->fOrient) {
				o->fOrient = now;
				cand = 0;
				IOHIDEvent *e = IOHIDEvent::orientationEvent(ts, kIOHIDOrientationTypeCMUsage);
				if (e != NULL) {
					e->setIntegerValue(kIOHIDEventFieldOrientationDeviceOrientationUsage, (SInt32)now);
					/* the sensor time, where locationd reads it */
					uint64_t st = ts;
					IOHIDEvent *c = IOHIDEvent::vendorDefinedEvent(ts, 0xff15, 2, 0, (UInt8 *)&st, sizeof(st));
					if (c != NULL) {
						e->appendChild(c);
						c->release();
					}
				}
				IOLog("sns hid: orientation %u (gravity %d %d %d mg)\\n", now, (int)(((int64_t)gx * 1000) >> 16),
				    (int)(((int64_t)gy * 1000) >> 16), (int)(((int64_t)gz * 1000) >> 16));
				o->post(e);
			}
'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
old = '''			const int32_t on = 0x0000b333;      /* 0.7 g: the axis must clearly point at the ground */
			if (az > on && az > ax && az > ay) {
				now = gz < 0 ? 105 : 106;       /* face up / face down */
			} else if (ay > on && ay > ax) {
				now = gy < 0 ? 101 : 102;       /* portrait / upside down */
			} else if (ax > on && ax > ay) {
				now = gx > 0 ? 103 : 104;       /* landscape left (top to the left) / right */
			}
'''
new = '''			/* lavender (mk_orientts.py): flat only within ~25 degrees of lying down; otherwise the side that
			 * points down in the screen's plane, with a band between the two where the last answer stays */
			const int32_t flat = 0x0000e666;    /* 0.90 g across the screen */
			const int32_t low = 0x00005999;     /* 0.35 g in its plane */
			if (az > flat) {
				now = gz < 0 ? 105 : 106;       /* face up / face down */
			} else if (ay > low && ay * 2 > ax * 3) {
				now = gy < 0 ? 101 : 102;       /* portrait / upside down */
			} else if (ax > low && ax * 2 > ay * 3) {
				now = gx < 0 ? 103 : 104;       /* landscape left (top to the left, the left side down) / right */
			}
'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
old = '''	/* lavender (mk_snsfake.py): DIAG lv:snsfake, a value + 1 (0 = the real reading) */
'''
new = '''	/* lavender (mk_orientts.py): SMGR's frame (x up the screen, y to its right, z into it) -> Android's */
	if (kind == LVS_ACCEL || kind == LVS_GYRO || kind == LVS_MAG) {
		int32_t t = x;
		x = y;
		y = t;
		z = -z;
	}
	/* lavender (mk_snsfake.py): DIAG lv:snsfake, a value + 1 (0 = the real reading) */
'''
assert s.count(old) == 1, s.count(old)
open(path, 'w', newline='').write(s.replace(old, new))
print('mk_orientts: ok')
