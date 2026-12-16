"""lavender: Silver conversion bands with fewer Gold ones (patch 1471).

lv_cam_ebands (1453) added Silver bands only next to all four Gold bands. While recording, the four Gold bands took
every Gold core for ~12 ms of each frame at kernel priority, just when mediaserverd rotated the frame before: its
M2S call took 30-40 ms and recorded video ran at ~22 frames a second (with the rotation skipped, 30; runs sk1216a,
cb1216a-d). Now Silver bands may follow any number of Gold ones (lv_cam_bands=2 lv_cam_ebands=4: two Gold cores
stay free); a band is on Silver when its index is at or past lv_cam_bands. Default now lv_cam_bands=1
lv_cam_ebands=4: 93 frames in 3.1-3.3 s (~28-30 a second, runs gs1216c/d), conversion 14-20 ms a frame, photo and
preview unchanged (run gr1216a). 2 Gold + 4 Silver: ~28; the old 4 Gold: ~22. lv_cam_bands=4 lv_cam_ebands=0: as
before.

usage: python mk_ispgoldsilver.py XNU_TREE   (after mk_ispebands.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static uint32_t s_cam_ebands, s_cam_ewt = 40;''',
    '''static uint32_t s_cam_ebands = 4, s_cam_ewt = 40;     /* (mk_ispgoldsilver.py) default: 4 Silver bands */''')
sub('''static uint32_t s_cam_bands = ISP_NGOLD, s_band_threads;''',
    '''static uint32_t s_cam_bands = 1, s_band_threads;       /* (mk_ispgoldsilver.py) default: 1 Gold band */
static uint32_t s_cam_gold = ISP_NGOLD;         /* lavender (mk_ispgoldsilver.py): bands 0 .. s_cam_gold - 1 on Gold */''')
sub('''	if (k >= ISP_NGOLD) {
		thread_bind_cluster_type''', '''	if (k >= s_cam_gold) {
		thread_bind_cluster_type''')
sub('''	s_cam_ebands = s_cam_bands == ISP_NGOLD && s_cam_ebands <= ISP_NBAND - ISP_NGOLD ? s_cam_ebands : 0;''',
    '''	s_cam_ebands = s_cam_ebands <= ISP_NBAND - ISP_NGOLD ? s_cam_ebands : 0;      /* (mk_ispgoldsilver.py) any Gold count */
	s_cam_gold = s_cam_bands;''')
sub('''k < ISP_NGOLD ? 100 : s_cam_ewt;''', '''k < s_cam_gold ? 100 : s_cam_ewt;''', 2)
open(p, 'w', newline='\n').write(s)
print('mk_ispgoldsilver: ok')
