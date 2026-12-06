"""lavender: "LV WLED" lines for the whole session, at most four a second (patch 1265).

Only the first 12 WLED level changes were logged, so a brightness slider moved later could not be
followed in the log. Now a change is logged when 250 ms have passed since the last line (a fade's
steps in between are skipped); errors always.

usage: python mk_wledlog.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	static uint32_t logs;
	if (logs++ < 12 || r != 0) {
		IOLog("LV WLED: level %#x (panel scale %#x): %d\\n", w, level, r);
	}''', '''	/* lavender (mk_wledlog.py): every change, at most one line per 250 ms */
	static uint64_t last_log;
	uint64_t now = mach_absolute_time(), ns = 0;
	absolutetime_to_nanoseconds(now - last_log, &ns);
	if (last_log == 0 || ns >= 250 * NSEC_PER_MSEC || r != 0) {
		last_log = now;
		IOLog("LV WLED: level %#x (panel scale %#x): %d\\n", w, level, r);
	}''')
open(path, 'w', newline='\n').write(s)
print('ok')
