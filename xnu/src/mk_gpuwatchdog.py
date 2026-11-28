"""lavender: a GPU watchdog - a submission not done for 2 s is a hang, whoever waits or not (patch 1184).

The rare GPU hangs (RBBM_STATUS 800001c1, the CP inside an IB1) are found only by gpuWait(), and only when
its caller waits 1 s or more ("no answer"). Some stop unnoticed: the LVM line shows "gpu 100 % sub 0
rec 0/0" for minutes (bg1; ra2's bench: no frames) - the display's waits are short, nobody waits long
enough, nothing is reset and the screen stays frozen. Now LavenderMetrics' thread calls
redwood_gpu_watchdog() once a second: it watches the newest submission that is not done; when that one
is still not done lv_gpu_wd_ms later (default 2000; 0: off), it is reported and the GPU reset the usual
way (gpuHung: report, a5xx-style recovery, 1182's safe set-up). The log says "no progress" instead of
"no answer".

usage: python mk_gpuwatchdog.py XNU_TREE   (after mk_gpu588.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rg = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(rg, '''/* Wait for the 3D core to be done with submission `fence`; with the lock held, which is let go of while waiting. */''',
      '''/*
 * lavender (mk_gpuwatchdog.py): once a second from LavenderMetrics - the newest submission not done is
 * watched; still not done lv_gpu_wd_ms later (default 2000, 0 off): reported and reset as gpuWait() does.
 */
extern "C" void redwood_gpu_watchdog(void);
void
redwood_gpu_watchdog(void)
{
	static int limit_ms = -1;
	static uint32_t watched;
	static uint64_t since;

	if (limit_ms < 0) {
		uint32_t v = 2000;
		PE_parse_boot_argn("lv_gpu_wd_ms", &v, sizeof(v));
		limit_ms = (int)v;
	}
	if (limit_ms == 0 || gGPULock == NULL || !redwood_gpu_ready()) {
		return;
	}
	IOLockLock(gGPULock);
	uint64_t now = mach_absolute_time(), ns = 0;
	if (watched != 0 && !redwood_gpu_done(watched)) {
		absolutetime_to_nanoseconds(now - since, &ns);
		if (ns >= (uint64_t)limit_ms * NSEC_PER_MSEC && !gGPUReported) {
			IOLog("RedwoodGPU: submission %u not done after %llu ms\\n", watched, ns / NSEC_PER_MSEC);
			gpuHung("no progress");
			watched = 0;
		}
	} else {
		uint32_t last = redwood_gpu_last();
		watched = last != 0 && !redwood_gpu_done(last) ? last : 0;
		since = now;
	}
	IOLockUnlock(gGPULock);
}

/* Wait for the 3D core to be done with submission `fence`; with the lock held, which is let go of while waiting. */''')
lm = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(lm, '''extern "C" bool redwood_gpu_stats(uint64_t *busy, uint32_t *mhz, uint32_t *submits, uint32_t *recovered, uint32_t *failed);
''', '''extern "C" bool redwood_gpu_stats(uint64_t *busy, uint32_t *mhz, uint32_t *submits, uint32_t *recovered, uint32_t *failed);
extern "C" void redwood_gpu_watchdog(void);     /* RedwoodGPU.cpp (mk_gpuwatchdog.py) */
''')
patch(lm, '''		uint64_t busy = 0;
		uint32_t mhz = 0, sub = 0, rec = 0, fail = 0;
		if (redwood_gpu_stats(&busy, &mhz, &sub, &rec, &fail) && mhz != 0) {''', '''		redwood_gpu_watchdog();                 /* lavender: mk_gpuwatchdog.py */
		uint64_t busy = 0;
		uint32_t mhz = 0, sub = 0, rec = 0, fail = 0;
		if (redwood_gpu_stats(&busy, &mhz, &sub, &rec, &fail) && mhz != 0) {''')
print('ok')
