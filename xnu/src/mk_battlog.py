"""lavender: log every change of what SweetBattery tells iOS about power (patch 1261, diagnostics).

User report: the network indicator on the home screen goes missing (some boots for the whole session) and
the battery shows two charging bolts. Screenshots after a backboardd restart show both at once while the
status bar animates its charging bolt. If the published state flips (charging / not charging, full, the
static fallback before the gauge runs, charger status 7 "disabled"), each flip restarts that animation.
One line a change: external, charging, full, percent, charger status, and whether the gauge answered.

usage: python mk_battlog.py XNU_TREE   (after mk_battery.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


b = f'{tree}/iokit/Kernel/arm/SweetBattery.cpp'
patch(b, '''#include <IOKit/IOLib.h>
''', '''#include <IOKit/IOLib.h>
#include <kern/clock.h>              /* lavender (mk_battlog.py) */
''')
patch(b, '''	const unsigned capacity = (fDesign * percent + 50u) / 100u;
	setBatteryInstalled(true);''', '''	const unsigned capacity = (fDesign * percent + 50u) / 100u;
	{
		/* lavender (mk_battlog.py): one line each time what iOS is told changes */
		static unsigned last = ~0u;
		unsigned now = (external ? 1u : 0u) | (charging ? 2u : 0u) | (full ? 4u : 0u) | (measured ? 8u : 0u) | (percent << 4);
		if (now != last) {
			uint64_t ns = 0;
			absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
			IOLog("SWEET BATTERY: now external=%d charging=%d full=%d %u%% %s at %llu s\\n", external, charging, full,
			    percent, measured ? "measured" : "FALLBACK", ns / 1000000000ull);
			last = now;
		}
	}
	setBatteryInstalled(true);''')
patch(b, '''	bool full = external && state == 5;
	bool charging = external && state <= 4;''', '''	bool full = external && state == 5;
	bool charging = external && state <= 4;
	{
		static unsigned last_state = ~0u;       /* lavender (mk_battlog.py) */
		if (state != last_state) {
			IOLog("SWEET BATTERY: charger status %u (was %u), usb %d\\n", state, last_state, external);
			last_state = state;
		}
	}''')
print('ok')
