"""lavender: display on boosts the Gold clock like a touch does (patch 1311).

On waking, the lock screen's first frame came ~550 ms after display on and the second ~200 ms after
that (runs wf3x, wf1f): CoreAnimation started its next frame only 196 ms after the first, with the
Gold cores at 1113 MHz most of that second (LVF line, the governor of patch 1174 still low after
sleep). The first frame of iOS's wake animation is the wallpaper fading in from black (shader
"colour matrix" at 0), so it stayed on the panel those 200 ms: the dark blink users saw. Display on
now calls lv_cpu_touch(): the top step at once, held lv_cpu_touch_ms (1500) as after a touch.

boot-arg lv_wakeboost=0: no boost on display on (as before).

usage: python mk_wakeboost.py XNU_TREE   (after mk_wakefresh.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''/* lavender: lv_wakefresh / lv_wakelog (xnu/src/mk_wakefresh.py) */''',
    '''extern "C" void lv_cpu_touch(void);     /* LavenderMetrics.cpp (mk_cpudvfs.py) */
static int lv_wakeboost = -1;           /* lavender: boot-arg lv_wakeboost=0 (xnu/src/mk_wakeboost.py) */

/* lavender: lv_wakefresh / lv_wakelog (xnu/src/mk_wakefresh.py) */''')

rep('''				if (!off && lv_wakefresh) {''', '''				if (lv_wakeboost < 0) {
					lv_wakeboost = 1;
					PE_parse_boot_argn("lv_wakeboost", &lv_wakeboost, sizeof(lv_wakeboost));
				}
				if (!off && lv_wakeboost) {
					lv_cpu_touch();         /* lavender (mk_wakeboost.py): the Gold clock up, as for a touch */
				}
				if (!off && lv_wakefresh) {''')

open(path, 'w', newline='\n').write(s)
print('ok')
