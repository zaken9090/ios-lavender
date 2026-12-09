"""lavender: the orientation event carries the sensor time locationd asks for (patch 1352).

The interface never rotated: with gravity turned to landscape (lv:snsfake 2 103, run sn1210b) the orientation
service sent 103 and Safari stayed upright. locationd's CLOrientationNotifier::onIohidEvent takes the sensor
time of an orientation event from its first child (sensorTimeFromHidChildEvent: a vendor-defined event, usage
page 0xff15, usage 2, eight bytes of data) and drops every event whose time is not later than the last one
("Skipping stale orientation"). Our events had no child: time 0, never later than the 0 it starts with.

Now every orientation event has that child, with mach_absolute_time as the sensor time.

usage: python mk_orientts.py XNU_TREE   (after mk_snsfake.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/hid/SweetHID.cpp'
s = open(path, newline='').read()
old = '''				if (e != NULL) {
					e->setIntegerValue(kIOHIDEventFieldOrientationDeviceOrientationUsage, (SInt32)now);
				}
'''
new = '''				if (e != NULL) {
					e->setIntegerValue(kIOHIDEventFieldOrientationDeviceOrientationUsage, (SInt32)now);
					/* lavender (mk_orientts.py): the sensor time, where locationd reads it */
					uint64_t st = ts;
					IOHIDEvent *c = IOHIDEvent::vendorDefinedEvent(ts, 0xff15, 2, 0, (UInt8 *)&st, sizeof(st));
					if (c != NULL) {
						e->appendChild(c);
						c->release();
					}
				}
'''
assert s.count(old) == 1, s.count(old)
open(path, 'w', newline='').write(s.replace(old, new))
print('mk_orientts: ok')
