"""lavender: does IOSurfaceIsInUse see the display's holds on our scanout surfaces? (eagl.c, diagnostics)

xnu 1259/1260 still count GPU copies into a scanout surface the MDP is fetching, with its hold taken
(use count 1 in the kernel's state page). scan_pick() passes over surfaces IOSurfaceIsInUse() calls in use;
if that never sees the kernel's holds, the choice is round robin alone. The once-a-second scanout line
now also gives how many picks found the surface named a frame before (queued or on the panel: held)
in use, and how many found any of the four in use.

usage: python patch_scaninuse.py EAGL_C   (after patch_scanexcl.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static unsigned scan_passed;''', '''static unsigned scan_passed;
static unsigned scan_last_busy, scan_any_busy;  /* lavender: patch_scaninuse.py */''')
sub('''	{
		uint32_t me = IOSurfaceGetID(image->surface);
		bool passed = false;
''', '''	{
		uint32_t me = IOSurfaceGetID(image->surface);
		bool passed = false;
		bool any = false;

		for (int i = 0; i < 4; i++) {
			any = any || IOSurfaceIsInUse(scans[i].surface);
		}
		scan_any_busy += any;
		scan_last_busy += scan_last >= 0 && IOSurfaceIsInUse(scans[scan_last].surface);
''')
sub('''%u passed one the other display surface names''' + NL + '''",
			    scan_copies, scan_none, scan_passed);''', '''%u passed one the other display surface names; '''
    '''in use: the last one %u times, any %u times''' + NL + '''",
			    scan_copies, scan_none, scan_passed, scan_last_busy, scan_any_busy);''')
sub('''		scan_copies = scan_none = scan_passed = 0;''', '''		scan_copies = scan_none = scan_passed = scan_last_busy = scan_any_busy = 0;''')
open(path, 'w', newline='\n').write(s)
print('ok')
