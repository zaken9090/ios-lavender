"""lavender: a band job's description is written under the band threads' lock (xnu 1612).

Since Panorama's pipeline (mk_panopipe.py) two threads give work to the conversion's band threads: the frame tick (the
preview's dark fade, flushes) and the pipeline's step B (the enlargement to 4032x3024, its flush). One job runs at a
time, but each caller wrote its job into the shared description (s_fit: pointers, sizes, "this is a fade", "this is a
flush") before it took the lock and took the mark back after it gave the lock. A band thread that woke late for B's
enlargement could find the tick's next job there: it faded or flushed something and left its rows of the 12 MP picture
as they were two frames ago - a torn band in Panorama's preview, which the Camera application makes out of these
pictures (the user's "preview tears a little in a dark room": the fade is a job only in dim light). The enlargement's
tables and row buffers were shared the same way.

Now the lock is taken first: the description, the tables and the job all belong to its holder. The preview's own
enlargement (a picture the hardware could not make in the surface's size) takes it too.

usage: python mk_bandjob.py XNU_TREE (after mk_fitweight.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''static IOLock *s_band_mx;               /* the band threads: B's enlargement or a conversion */
''', '''static IOLock *s_band_mx;               /* the band threads: B's enlargement or a conversion */

/* lavender (mk_bandjob.py): the band threads for one job; its description (s_fit), the enlargement's tables too */
static IOLock *
isp_bands_take(void)
{
	IOLock *const mx = s_band_mx;
	if (mx != NULL) {
		IOLockLock(mx);
	}
	return mx;
}

static void
isp_bands_give(IOLock *mx)
{
	if (mx != NULL) {
		IOLockUnlock(mx);
	}
}
'''),
    # the preview's own enlargement
    ('''		const uint32_t g[8] = { sw, sw, sw, sh, dy->bytesPerRow, dc->bytesPerRow, W, H };
		if (!lv_neon_fit(py, pc, dva + dy->offset, dva + dc->offset, g)) {
			return false;
		}
''', '''		const uint32_t g[8] = { sw, sw, sw, sh, dy->bytesPerRow, dc->bytesPerRow, W, H };
		IOLock *const mx = isp_bands_take();    /* (mk_bandjob.py) */
		const bool fit = lv_neon_fit(py, pc, dva + dy->offset, dva + dc->offset, g);
		isp_bands_give(mx);
		if (!fit) {
			return false;
		}
'''),
    # the job itself no longer locks
    ('''	const uint32_t workers = s_band_threads;
	if (s_band_mx != NULL) {
		IOLockLock(s_band_mx);          /* lavender (mk_panopipe.py) */
	}
	const uint32_t bands_was = s_job.bands;
''', '''	const uint32_t workers = s_band_threads;       /* (mk_bandjob.py) the caller holds the band threads */
	const uint32_t bands_was = s_job.bands;
'''),
    ('''	s_job.bands = bands_was;
	if (s_band_mx != NULL) {
		IOLockUnlock(s_band_mx);
	}
	return true;
''', '''	s_job.bands = bands_was;
	return true;
'''),
    # the fade
    ('''	s_fit.s[0] = y;
	s_fit.d[0] = c;
	s_fit.g[0] = w;
	s_fit.g[1] = h;
	s_fit.g[2] = lo;
	s_fit.g[3] = hi;
	s_fit.fade = 1;
	const bool ok = isp_fit_run();
	s_fit.fade = 0;
	return ok;
''', '''	IOLock *const mx = isp_bands_take();    /* (mk_bandjob.py) */
	s_fit.s[0] = y;
	s_fit.d[0] = c;
	s_fit.g[0] = w;
	s_fit.g[1] = h;
	s_fit.g[2] = lo;
	s_fit.g[3] = hi;
	s_fit.fade = 1;
	const bool ok = isp_fit_run();
	s_fit.fade = 0;
	isp_bands_give(mx);
	return ok;
'''),
    # the flush
    ('''		s_fit.s[0] = va;
		s_fit.len = len;
		const bool ok = isp_fit_run();
		s_fit.len = 0;
		if (ok) {
''', '''		IOLock *const mx = isp_bands_take();    /* (mk_bandjob.py) */
		s_fit.s[0] = va;
		s_fit.len = len;
		const bool ok = isp_fit_run();
		s_fit.len = 0;
		isp_bands_give(mx);
		if (ok) {
'''),
    # the enlargement
    ('''	if (s_band_threads == 0 || g[7] < 1024) {
		return lv_neon_fit(sy, sc, dy, dc, g);
	}
	if (!lv_neon_fit_part(sy, sc, dy, dc, g, 0, 0)) {       /* can it be done; the tables */
		return false;
	}
	s_fit.s[0] = sy;
	s_fit.s[1] = sc;
	s_fit.d[0] = dy;
	s_fit.d[1] = dc;
	memcpy(s_fit.g, g, sizeof(s_fit.g));
	return isp_fit_run() || lv_neon_fit(sy, sc, dy, dc, g);
''', '''	IOLock *const mx = isp_bands_take();    /* (mk_bandjob.py) */
	bool ok;
	if (s_band_threads == 0 || g[7] < 1024) {
		ok = lv_neon_fit(sy, sc, dy, dc, g);
	} else if (!lv_neon_fit_part(sy, sc, dy, dc, g, 0, 0)) {        /* can it be done; the tables */
		ok = false;
	} else {
		s_fit.s[0] = sy;
		s_fit.s[1] = sc;
		s_fit.d[0] = dy;
		s_fit.d[1] = dc;
		memcpy(s_fit.g, g, sizeof(s_fit.g));
		ok = isp_fit_run() || lv_neon_fit(sy, sc, dy, dc, g);
	}
	isp_bands_give(mx);
	return ok;
'''),
])
print('mk_bandjob: ok')
