r"""lavender: no black frame before the screen fades out (patch 1367).

Seen by the user (2026-12-10): the lock screen "flashes" right after boot and when the phone is locked. lv_bandlog
(mk_dispdiag.py) shows it in the frames: iOS dims the lock screen over six frames, then one frame is all black,
then the dimmed picture is back and the backlight fades out (mk_sleepramp.py). The black one is the swap without
a layer that backboardd sends before every display-off, which mk_blankswap.py paints black. iOS means "nothing to
show" - the panel is about to go off - but our backlight is still fading over the next quarter of a second.

Now such a swap changes nothing while the display is on: the last picture stays on the panel and fades out with
the backlight. With the display off it is black as before. lv_blank_keep=0: black always (as 1350).

usage: python mk_blankkeep.py XNU_TREE   (after mk_dispdiag.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(p, newline='').read()
old = '''	if (lv_copy_drawn == 0) {
		/* lavender (mk_blankswap.py): no layer: black, not whatever this back buffer last held */
'''
new = '''	if (lv_copy_drawn == 0) {
		/* lavender (mk_blankkeep.py): with the display on the last picture stays (the backlight fades over it) */
		static int keep = -1;
		if (keep < 0) {
			keep = 1;
			PE_parse_boot_argn("lv_blank_keep", &keep, sizeof(keep));
		}
		if (keep && !fPowerOff && fScanPhys != 0) {
			if (lv_blank_said < 8) {
				lv_blank_said++;
				IOLog("SWEET FB: swap %u has no layer to show: the last picture stays\\n", get32(rec, 0x50));
			}
			lv_flush_release(this);
			return;
		}
		/* lavender (mk_blankswap.py): no layer: black, not whatever this back buffer last held */
'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(p, 'w', newline='').write(s)
print('ok')
