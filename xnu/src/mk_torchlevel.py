"""lavender: a new flashlight level reaches the LEDs (patch 1466).

The flashlight's level slider wrote the new target current (ITARGET 0x43/0x44) while the LEDs were lit; the
PM660L flash block takes the target only when its module is enabled: the LEDs kept the first level (log
"now 90 mA" while the sensor's gain stayed at the 15 mA value; 2026-12-15 user: "only the first level works").
Now a new level switches the channels off (0x4c bits 1:0), writes the target and switches them on again, as
Linux's brightness_set does (a few microseconds dark, not visible).

usage: python mk_torchlevel.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/bsd/dev/sweet_torch.c'
s = open(p, newline='').read()
old = '''				v = (uint8_t)(torch_ma / 5 - 1);
				for (unsigned ch = 0; ch < 2; ch++) {
					bad |= treg(1, 0x43 + ch, &v);
				}'''
assert s.count(old) == 1
s = s.replace(old, '''				v = (uint8_t)(old[12] & ~3u);   /* (mk_torchlevel.py) off: the target is taken at enable */
				bad |= treg(1, 0x4c, &v);
				v = (uint8_t)(torch_ma / 5 - 1);
				for (unsigned ch = 0; ch < 2; ch++) {
					bad |= treg(1, 0x43 + ch, &v);
				}
				v = (uint8_t)(old[12] | 3);
				bad |= treg(1, 0x4c, &v);''')
open(p, 'w', newline='\n').write(s)
print('mk_torchlevel: ok')
