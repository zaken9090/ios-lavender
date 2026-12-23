"""lavender: mediaserverd's idle memory limit is not for a mediaserverd that works (patch 1593).

iOS gives mediaserverd 1600 MB while it counts as active and 75 MB (here 135, patch 1551) otherwise, and on this phone it
switches between the two in bursts that have nothing to do with the camera (66 times at an unlock, for the wallpaper's
movie) or not at all in a boot. So the camera often ran under the idle limit: Photo holds 295 MB, Portrait 345, Photo
after it 362 (the GPU driver's buffers are in the process here, 190-265 MB of that), and iOS's own preparation of the
camera's effects after a boot 479 MB for half a minute. Every test and every build checked by hand had lv_msd_extra=300
on its command line; a plain boot killed mediaserverd whenever the idle limit was the one in force.

Over the idle limit, mediaserverd now gets the active one while a camera streams or it has given the GPU work in the last
10 s. After that work its footprint is 52-67 MB (userland: freedreno-botrim.patch), under either limit.
lv_msd_busy=0: as before.

usage: python mk_msdbusy.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def edit(rel, pairs):
    p = f'{tree}/{rel}'
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (rel, s.count(a), a[:70])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('bsd/kern/kern_memorystatus.c', [('''int
memorystatus_update(proc_t p, int priority, uint64_t user_data,''', '''/* lavender (mk_msdbusy.py): the idle limit is not for a mediaserverd that works */
volatile uint64_t lv_msd_gpu_stamp;     /* its last GPU submission (RedwoodGPU.cpp) */
int32_t lv_msd_active_mb = 1600;        /* the active limit iOS asked for last (task.c) */
extern int lv_isp_running(void);        /* LavenderIsp.cpp */
int32_t lv_msd_busy_limit(int32_t mb);
int32_t
lv_msd_busy_limit(int32_t mb)
{
	static int on = -1;
	if (on < 0) {
		on = 1;
		(void)PE_parse_boot_argn("lv_msd_busy", &on, sizeof(on));
	}
	if (on == 0 || mb <= 0 || mb >= lv_msd_active_mb) {
		return mb;
	}
	const uint64_t stamp = lv_msd_gpu_stamp;
	uint64_t ns = ~0ull;
	if (stamp != 0) {
		absolutetime_to_nanoseconds(mach_absolute_time() - stamp, &ns);
	}
	return lv_isp_running() != 0 || ns < 10000000000ull ? lv_msd_active_mb : mb;
}

int
memorystatus_update(proc_t p, int priority, uint64_t user_data,''')])

edit('osfmk/kern/task.c', [
    ('''		const int had = (int)(max_footprint >> 20), want = lv_msd_limit(had);
''', '''		extern int32_t lv_msd_busy_limit(int32_t mb);  /* lavender (mk_msdbusy.py) */
		const int had = (int)(max_footprint >> 20), want = lv_msd_busy_limit(lv_msd_limit(had));
'''),
    ('''		new_limit_mb = lv_msd_limit(asked);
''', '''		new_limit_mb = lv_msd_limit(asked);
		if (memlimit_is_active) {               /* lavender (mk_msdbusy.py) */
			extern int32_t lv_msd_active_mb;
			lv_msd_active_mb = new_limit_mb;
		}
'''),
])

edit('iokit/Kernel/arm/RedwoodGPU.cpp', [
    ('''static void
lv_who_add(uint32_t words)
{
	char name[20];
	unsigned i;

	proc_selfname(name, sizeof(name));
''', '''extern "C" volatile uint64_t lv_msd_gpu_stamp;  /* lavender (mk_msdbusy.py), bsd/kern/kern_memorystatus.c */

static void
lv_who_add(uint32_t words)
{
	char name[20];
	unsigned i;

	proc_selfname(name, sizeof(name));
	if (strncmp(name, "mediaserverd", sizeof(name)) == 0) {
		lv_msd_gpu_stamp = mach_absolute_time();
	}
'''),
])

p = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()
assert 'lv_isp_running' not in s
s = s.rstrip('\n') + '''

/* lavender (mk_msdbusy.py): a camera streams (for mediaserverd's memory limit, bsd/kern/kern_memorystatus.c) */
extern "C" int lv_isp_running(void);
extern "C" int
lv_isp_running(void)
{
	return s_isp_run != 0;
}
'''
open(p, 'w', newline='\n').write(s)
print('ok')
