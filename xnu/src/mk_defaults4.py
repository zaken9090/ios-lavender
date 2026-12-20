"""lavender: the backlight is iOS's own by default, and the panel sleeps with the display (patch 1547).

- sweetbl=1 (was 0: CoreBrightness's colour filter was too much for the CPU renderer of the first days; the GPU draws it now). Without
  it iOS had no backlight to fade: at a lock its picture animation (the edges darken first) played at full brightness and stopped half
  way, then our own fade of 300 ms came over the still frame. The user saw the top and the bottom go dark and the centre late.
  With it CoreBrightness fades in ~220 ms together with the animation.
- lv_panel_sleep=3 (was 0): the panel's sleep mode while the display is off: 850 -> 581 mW. Wake, touch and long sleeps checked by the
  user on 2026-12-20.

usage: python mk_defaults4.py XNU_TREE (after mk_panelsleep.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(p, newline='').read()
a = '''		uint32_t blOn = 0;
		(void)PE_parse_boot_argn("sweetbl", &blOn, sizeof(blOn));
'''
assert s.count(a) == 1
s = s.replace(a, a.replace('blOn = 0;', 'blOn = 1;      /* lavender (mk_defaults4.py): was 0 */'))
a = '''	(void)PE_parse_boot_argn("lv_panel_sleep", &fPanelSleep, sizeof(fPanelSleep));
'''
assert s.count(a) == 1
s = s.replace(a, '	fPanelSleep = 3;        /* lavender (mk_defaults4.py): was 0 */\n' + a)
open(p, 'w', newline='\n').write(s)
print('mk_defaults4: ok')
