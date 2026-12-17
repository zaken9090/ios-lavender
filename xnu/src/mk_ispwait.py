"""lavender: the camera thread sleeps while the other bands finish (patch 1479).

isp_fill_camera() polled s_job_done in a delay(5) loop: the Gold core spun for as long as the Silver bands took
longer than its own one, in every camera frame. The last band to finish now wakes it. The camera frame log line
also gives each band's time, to check the Gold : Silver split (lv_cam_ewt).

usage: python mk_ispwait.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''static volatile SInt32 s_job_done;
''', '''static volatile SInt32 s_job_done;
static uint32_t s_band_us[ISP_NBAND];           /* lavender (mk_ispwait.py): each band's time in the last frame */
''')
sub('''static void
isp_band_worker(void *arg, wait_result_t)
{
''', '''/* lavender (mk_ispwait.py) */
static void
isp_band_timed(unsigned k)
{
	uint64_t ns;
	const uint64_t t0 = mach_absolute_time();
	isp_band(k);
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	s_band_us[k] = (uint32_t)(ns / 1000);
}

static void
isp_band_worker(void *arg, wait_result_t)
{
''')
sub('''			isp_band(k);
		}
		OSMemoryBarrier();
		OSIncrementAtomic(&s_job_done);
		IOLockLock(s_band_lock);
''', '''			isp_band_timed(k);
		}
		OSMemoryBarrier();
		IOLockLock(s_band_lock);
		if ((uint32_t)OSIncrementAtomic(&s_job_done) + 1 >= s_band_threads) {    /* (mk_ispwait.py) the last one */
			IOLockWakeup(s_band_lock, (void *)&s_job_done, true);
		}
''')
a = s.index('	isp_band(0);\n	for (uint32_t i = 0; workers != 0')
b = s.index('	OSMemoryBarrier();\n	uint64_t ysum = 0, asum = 0')
s = s[:a] + '''	isp_band_timed(0);
	if (workers != 0) {                     /* lavender (mk_ispwait.py): asleep until the last band wakes us */
		AbsoluteTime end;
		clock_interval_to_deadline(200, kMillisecondScale, &end);
		IOLockLock(s_band_lock);
		while ((uint32_t)s_job_done < workers) {
			if (IOLockSleepDeadline(s_band_lock, (void *)&s_job_done, end, THREAD_UNINT) == THREAD_TIMED_OUT) {
				break;
			}
		}
		const uint32_t done = (uint32_t)s_job_done;
		IOLockUnlock(s_band_lock);
		if (done < workers) {           /* the band threads are stuck; this thread alone from now on */
			LOG("camera: the band threads did not finish (%u of %u): one band from now on", done, workers);
			s_band_threads = 0;
		}
	}
''' + s[b:]
i = s.index('		LOG("camera frame %u: raw %u (%ux%u) -> ')
s = s[:i] + '''		LOG("camera bands: %u %u %u %u %u us", s_band_us[0], s_band_us[1], s_band_us[2], s_band_us[3],
		    s_band_us[4]);          /* (mk_ispwait.py) */
''' + s[i:]
open(p, 'w', newline='\n').write(s)
print('mk_ispwait: ok')
