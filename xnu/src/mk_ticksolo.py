"""lavender: one frame tick of the camera at a time (patch 1595).

The ISP's frame tick is a thread call that arms itself again when its work is done, and the start of a stream arms it
too. Its work is written for one thread: the hardware ISP's and the CPP's state, the frame in the pipe, the band job.
A tick still at work when the next stream started (the stream's stop takes the sensor away under it, and its waits run
out later than iOS takes to start the next mode) armed the tick once more at its end: from then on two ticks ran side
by side, each longer than a frame period because of the other, so neither chain ended. Seen in Slo-mo (60 frames/s, a
tick of 13 ms in a period of 16.7): 60 ms a tick at 60 frames/s, the picture trembling; then calls of the picture's
conversion that took up to 37 s, 2 frames/s, and iOS's "Frame Receive Timeout": it closed and opened the camera every
4.7 s for as long as the mode stayed (83 times in one run), every new start adding to the ticks at work.

Now a tick that comes while one is at work leaves at once (the one at work arms the next, also when the one that left
was its own), and a stop first lets the tick at work end (300 ms at most) and holds new ones off before it takes the
sensor away. A tick of more than 250 ms and ticks that met one at work are logged. lv_isp_solo=0: as before.

usage: python mk_ticksolo.py XNU_TREE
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


edit('iokit/Kernel/arm/LavenderIsp.cpp', [(
    '''static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)
{
	if (!s_isp_run) {
		return;
	}
	const uint32_t po = s_isp_run == 2 ? ISP_TP : 0;        /* lavender (mk_isptele.py) */
''',
    '''static void
isp_frame_tick_one(void)                /* lavender (mk_ticksolo.py): the tick's work; isp_frame_tick() lets one in */
{
	if (!s_isp_run) {
		return;
	}
	const uint32_t po = s_isp_run == 2 ? ISP_TP : 0;        /* lavender (mk_isptele.py) */
'''), (
    '''	isp_arm();
}

static void
isp_take_buffers(const char *who, IOExternalMethodArguments *args)
''',
    '''	isp_arm();
}

/*
 * lavender (mk_ticksolo.py): one frame tick at a time. The tick arms itself at its end and a stream's start arms it too;
 * one still at work then (its waits ran out late: the stop took the sensor away under it) made two chains of ticks side
 * by side in code written for one thread: Slo-mo at 60 ms a tick, then conversions of tens of seconds and iOS's
 * "Frame Receive Timeout" every 4.7 s. A tick that meets one at work leaves; the one at work arms the next.
 */
static volatile UInt32 s_tick_busy, s_tick_again, s_tick_hold;
static uint32_t s_tick_solo = 1, s_tick_met, s_tick_long;

static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)
{
	static bool parsed;
	if (!parsed) {
		parsed = true;
		(void)PE_parse_boot_argn("lv_isp_solo", &s_tick_solo, sizeof(s_tick_solo));
	}
	if (!s_tick_solo) {
		isp_frame_tick_one();
		return;
	}
	s_tick_again = 1;                       /* (before the try: the one at work looks after it has let go) */
	OSMemoryBarrier();
	if (!OSCompareAndSwap(0, 1, &s_tick_busy)) {
		s_tick_met++;
		return;
	}
	s_tick_again = 0;
	OSMemoryBarrier();
	if (!s_tick_hold) {                     /* (a stop waits for the tick at work and wants no new one) */
		const uint64_t t0 = mach_absolute_time();
		isp_frame_tick_one();
		uint64_t ns = 0;
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		if (ns > 250000000ull && s_tick_long++ < 20) {
			LOG("t=%u a frame tick took %llu ms", isp_ms(), ns / 1000000);
		}
	}
	s_tick_busy = 0;
	OSMemoryBarrier();
	if (OSCompareAndSwap(1, 0, &s_tick_again) && s_isp_run && !s_tick_hold) {
		isp_arm();                      /* one came meanwhile and left: maybe the one this tick had armed */
	}
}

static void
isp_take_buffers(const char *who, IOExternalMethodArguments *args)
'''), (
    '''static void
isp_stop_frames(void)
{
	if (s_isp_lock != NULL) {               /* lavender (mk_isptele.py) */
		IOLockLock(s_isp_lock);
		s_isp_gen[1]++;
		IOLockUnlock(s_isp_lock);
	}
''',
    '''static void
isp_stop_frames(void)
{
	/* lavender (mk_ticksolo.py): the tick at work ends with the sensor still there, and no new one begins */
	if (s_tick_solo) {
		s_tick_hold = 1;
		OSMemoryBarrier();
		uint32_t ms = 0;
		for (; s_tick_busy && ms < 300; ms += 2) {
			IOSleep(2);
		}
		if (s_tick_busy) {
			LOG("t=%u stop: the frame tick is still at work after %u ms", isp_ms(), ms);
		}
		if (s_tick_met != 0) {
			LOG("t=%u %u frame ticks came while one was at work", isp_ms(), s_tick_met);
			s_tick_met = 0;
		}
	}
	if (s_isp_lock != NULL) {               /* lavender (mk_isptele.py) */
		IOLockLock(s_isp_lock);
		s_isp_gen[1]++;
		IOLockUnlock(s_isp_lock);
	}
'''), (
    '''		/* lavender (mk_ispreturn.py): the queued buffers stay for ReturnAllUnusedBuffers (0x104) */
		IOLockLock(s_isp_lock);
		s_isp_gen[0]++;
		IOLockUnlock(s_isp_lock);
	}
}
''',
    '''		/* lavender (mk_ispreturn.py): the queued buffers stay for ReturnAllUnusedBuffers (0x104) */
		IOLockLock(s_isp_lock);
		s_isp_gen[0]++;
		IOLockUnlock(s_isp_lock);
	}
	s_tick_hold = 0;                        /* lavender (mk_ticksolo.py) */
}
''')])
print('ok')
