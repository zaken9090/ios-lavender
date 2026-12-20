"""lavender: a thread that works on somebody's picture is never left behind (patch 1546).

The scaler and the camera split a picture between threads and waited 200-300 ms for them; after that the caller went on alone. But the
threads still had the job: the caller's stack, the caller's mapping of the surfaces, the next job's numbers written over this one's.
A thread that came late read and wrote through all that. The waits have no end now; a late one is said once in the log.

usage: python mk_bandwait.py XNU_TREE (after mk_vfefetch.py)
"""
import sys

d = sys.argv[1] + '/iokit/Kernel/arm/'


def patch(f, pairs):
    s = open(d + f, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:90])
        s = s.replace(a, b)
    open(d + f, 'w', newline='\n').write(s)


def wait(ms, ind, who):
    t = '\t' * ind
    old = (f'{t}AbsoluteTime end;\n{t}clock_interval_to_deadline({ms}, kMillisecondScale, &end);\n{t}IOLockLock(s_band_lock);\n'
           f'{t}while ((uint32_t)s_job_done < workers) {{\n'
           f'{t}\tif (IOLockSleepDeadline(s_band_lock, (void *)&s_job_done, end, THREAD_UNINT) == THREAD_TIMED_OUT) {{\n'
           f'{t}\t\tbreak;\n{t}\t}}\n{t}}}\n')
    new = (f'{t}AbsoluteTime end;\n{t}bool late = false;                 /* (mk_bandwait.py) */\n'
           f'{t}clock_interval_to_deadline({ms}, kMillisecondScale, &end);\n{t}IOLockLock(s_band_lock);\n'
           f'{t}while ((uint32_t)s_job_done < workers) {{\n'
           f'{t}\tif (IOLockSleepDeadline(s_band_lock, (void *)&s_job_done, end, THREAD_UNINT) == THREAD_TIMED_OUT) {{\n'
           f'{t}\t\tif (!late) {{\n{t}\t\t\tLOG("camera: {who} late (%u of %u done)", (uint32_t)s_job_done, workers);\n{t}\t\t}}\n'
           f'{t}\t\tlate = true;\n{t}\t\tclock_interval_to_deadline(1000, kMillisecondScale, &end);\n{t}\t}}\n{t}}}\n')
    return old, new


patch('LavenderIsp.cpp', [wait(300, 1, 'threads of a photo'), wait(200, 2, 'band threads'), (
    '''	const uint32_t done = (uint32_t)s_job_done;
	IOLockUnlock(s_band_lock);
	s_fit.on = false;
	if (done < workers) {
		LOG("camera: the band threads did not finish (%u of %u): one band from now on", done, workers);
		s_band_threads = 0;
		return false;
	}
	return true;
''', '''	IOLockUnlock(s_band_lock);
	s_fit.on = false;
	return true;
'''), ('''		const uint32_t done = (uint32_t)s_job_done;
		IOLockUnlock(s_band_lock);
		if (done < workers) {           /* the band threads are stuck; this thread alone from now on */
			LOG("camera: the band threads did not finish (%u of %u): one band from now on", done, workers);
			s_band_threads = 0;
		}
''', '''		IOLockUnlock(s_band_lock);
''')])
patch('LavenderM2Scaler.cpp', [('''		if (IOLockSleepDeadline(s_m2s_slock, (void *)&s_m2s_sdone, *(AbsoluteTime *)&dl, THREAD_UNINT) == THREAD_TIMED_OUT) {
			break;
		}
	}
	bool ok = s_m2s_sdone >= n;
	IOLockUnlock(s_m2s_slock);
	OSMemoryBarrier();
	if (!ok) {              /* stuck bands: the whole picture here, the bands off from now on */
		LOG("scaled rows: the Silver bands did not finish in 200 ms; off from now on");
		s_m2s_sthreads = 0;
		m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, dh);
	}
''', '''		if (IOLockSleepDeadline(s_m2s_slock, (void *)&s_m2s_sdone, *(AbsoluteTime *)&dl, THREAD_UNINT) == THREAD_TIMED_OUT) {
			/* (mk_bandwait.py) they work on this caller's picture: it stays until they are done */
			if (!late) {
				LOG("scaled rows: Silver bands late (%u of %u done)", s_m2s_sdone, n);
			}
			late = true;
			clock_interval_to_deadline(1000, kMillisecondScale, &dl);
		}
	}
	IOLockUnlock(s_m2s_slock);
	OSMemoryBarrier();
'''), ('''	uint64_t dl;
	clock_interval_to_deadline(200, kMillisecondScale, &dl);
	while (s_m2s_sdone < n) {''', '''	uint64_t dl;
	bool late = false;
	clock_interval_to_deadline(200, kMillisecondScale, &dl);
	while (s_m2s_sdone < n) {''')])
print('mk_bandwait: ok')
