"""lavender: the CPP belongs to the frame tick, not to the thread a tick happened to run on (patch 1596).

Since Panorama's pipeline (the CPP has one user at a time, kept by a mutex with an owner) the owner was a thread. At
60 frames/s the tick begins a frame's noise reduction and the next tick ends it; the tick is a thread call, and a tick
that is late arms the next one "now": that one starts on another thread of the pool before the first has gone back to
it. Its end of the frame then did not give the CPP back (not the owner), and its begin of the next frame slept for the
owner without a time limit - with a pair of buffers in its hands and the chain of ticks ended. iOS reported "Frame
Receive Timeout" after 2 s, closed the camera and opened it again; the new start's tick ran on the owner's thread, went
on, and its give woke the sleeper, which carried on with a frame of the stream before. From then on Slo-mo restarted
every 4.7 s for as long as the mode was on (83 times in the run looked at; conversions of 9 and 37 s in the log). Only
after Panorama's pipeline had run once in the boot - iOS's own preparation after a boot does that - so the mode tours
that reach Slo-mo before Panorama never met it.

The owner is now "the tick" for whatever thread the tick works on, and a thread only for the others (Panorama's B).
lv_cpp_owner=0: a thread, as before.

usage: python mk_cppowner.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def edit(rel, pairs):
    p = f'{tree}/{rel}'
    s = open(p, newline='').read()
    for a, b, n in pairs:
        assert s.count(a) == n, (rel, s.count(a), a[:70])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('iokit/Kernel/arm/LavenderIsp.cpp', [(
    '''static void
isp_cpp_take(void)
{
''',
    '''/* lavender (mk_cppowner.py): the tick is one owner on every thread it runs on (it begins a frame in one tick and ends
 * it in the next, and two ticks need not be on the same thread of the pool) */
static volatile thread_t s_tick_thread;         /* the thread the frame tick works on now */
#define ISP_CPP_TICK ((thread_t)(uintptr_t)1)

static thread_t
isp_cpp_me(void)
{
	static uint32_t tick = 1, parsed;       /* lv_cpp_owner=0: a thread, as before */
	if (!parsed) {
		parsed = 1;
		(void)PE_parse_boot_argn("lv_cpp_owner", &tick, sizeof(tick));
	}
	const thread_t me = current_thread();
	return tick && me == s_tick_thread ? ISP_CPP_TICK : me;
}

static void
isp_cpp_take(void)
{
''', 1), (
    's_cpp_owner != current_thread()', 's_cpp_owner != isp_cpp_me()', 2), (
    's_cpp_owner = current_thread();', 's_cpp_owner = isp_cpp_me();', 1), (
    '''	if (!s_tick_solo) {
		isp_frame_tick_one();
		return;
	}
''',
    '''	if (!s_tick_solo) {
		s_tick_thread = current_thread();       /* (mk_cppowner.py) */
		isp_frame_tick_one();
		s_tick_thread = NULL;
		return;
	}
''', 1), (
    '''		const uint64_t t0 = mach_absolute_time();
		isp_frame_tick_one();
		uint64_t ns = 0;
''',
    '''		const uint64_t t0 = mach_absolute_time();
		s_tick_thread = current_thread();       /* (mk_cppowner.py) */
		isp_frame_tick_one();
		s_tick_thread = NULL;
		uint64_t ns = 0;
''', 1)])
print('ok')
