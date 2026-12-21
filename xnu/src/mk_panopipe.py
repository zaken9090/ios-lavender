"""lavender: Panorama's frames in a pipeline of two (patch 1574).

Panorama streams 4032x3024 pictures by the still route, every frame: VFE1 develops the raw frame and the darks are faded (A,
22 ms), then the CPP's noise reduction and the enlargement to 4032x3024 (B, 26 ms), then the preview's picture: 14 frames a
second. Now A of this frame and B of the frame before each run on a thread of their own while the tick makes the preview's
picture (B takes the CPP first, the preview's job comes after it); the tick waits for B before it sends the frame, the next tick for A before it starts. B's enlargement is split over
the conversion's band threads, which have one user at a time now (B's enlargement or the CPU's conversion of a picture). The
CPP has one user at a time too (B or the preview): locks around each job once the pipeline is in use. Buffers of their own (two for the developed pictures, one
for the CPP's). The picture iOS gets in a tick is the frame before (one frame later; the first one is done in line and given
twice). The back camera's stream only (not a photo, not the turned
front camera). lv_pano_pipe=0: in line as before.

usage: python mk_panopipe.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''extern "C" bool lv_cam_cpp_end(void);
''', '''extern "C" bool lv_cam_cpp_end(void);
/* lavender (mk_panopipe.py): one user of the CPP at a time once Panorama's pipeline runs (s_cpp_mx) */
static bool (*const s_cpp_begin_raw)(const uint64_t pl[4], const uint32_t st[2], uint32_t W, uint32_t H, uint32_t dg) = lv_cam_cpp_begin;
static bool (*const s_cpp_end_raw)(void) = lv_cam_cpp_end;
static IOLock *s_cpp_mx;
static IOLock *s_band_mx;               /* the band threads: B's enlargement or a conversion */
static volatile bool s_cpp_held;
static thread_t s_cpp_owner;

static void
isp_cpp_take(void)
{
	if (s_cpp_mx == NULL) {
		return;
	}
	IOLockLock(s_cpp_mx);
	while (s_cpp_held && s_cpp_owner != current_thread()) {
		IOLockSleep(s_cpp_mx, (event_t)&s_cpp_held, THREAD_UNINT);
	}
	s_cpp_held = true;
	s_cpp_owner = current_thread();
	IOLockUnlock(s_cpp_mx);
}

static void
isp_cpp_give(void)
{
	if (s_cpp_mx == NULL || !s_cpp_held || s_cpp_owner != current_thread()) {
		return;
	}
	IOLockLock(s_cpp_mx);
	s_cpp_held = false;
	s_cpp_owner = NULL;
	IOLockWakeup(s_cpp_mx, (event_t)&s_cpp_held, false);
	IOLockUnlock(s_cpp_mx);
}

static bool
isp_cpp_begin_one(const uint64_t pl[4], const uint32_t st[2], uint32_t W, uint32_t H, uint32_t dg)
{
	isp_cpp_take();
	const bool ok = s_cpp_begin_raw(pl, st, W, H, dg);
	if (!ok) {
		isp_cpp_give();
	}
	return ok;
}

static bool
isp_cpp_end_one(void)
{
	const bool ok = s_cpp_end_raw();
	isp_cpp_give();
	return ok;
}
#define lv_cam_cpp_begin isp_cpp_begin_one
#define lv_cam_cpp_end isp_cpp_end_one
''')
sub('''static bool
isp_develop_still(SweetSurface *s, uint64_t raw, const uint32_t g0[8], bool rot)
{''', '''/* lavender (mk_panopipe.py): the stream's stills in two steps on two threads */
static bool s_still_stream;             /* the tick fills a stream's still (pool 1), not a photo */
static uint32_t s_pano_pipe = 1;
static struct {
	uint64_t dpa[2], opa;
	uint8_t *dva[2], *ova;
	uint32_t cur;                   /* the developed buffer A fills now */
	uint32_t geo[7];                /* B's frame: w, h, stride, x, y, chroma at, used width */
	uint64_t last;
	IOLock *lock;
	thread_call_t tc;
	volatile uint32_t state;        /* A: 0 none, 1 working, 2 done, 3 failed */
	uint32_t job;                   /* the buffer A fills */
	uint64_t raw;
	uint32_t a[7], at, oh, stride;
	uint32_t geo_next[7];           /* the geometry of A's frame */
	thread_call_t tcb;              /* B */
	volatile uint32_t bstate, bcpp;
	uint32_t bjob;
	uint8_t *dv;
	const struct sweet_surface_plane *yp, *cp;
	SweetSurface *bsurf;            /* B's surface, held until the tick has waited for it */
	uint64_t a_sum, b_sum, w_sum;
	uint32_t n;
} s_pp;

static bool
isp_pp_bufs(void)
{
	if (s_pp.ova != NULL) {
		return true;
	}
	static bool tried;
	if (tried) {
		return false;
	}
	tried = true;
	for (int i = 0; i < 3; i++) {
		void *v = NULL;
		const uint64_t pa = topaz_gpu_pool_alloc(ISP_CPP_BUF, &v);
		uint8_t *va = pa != 0 ? (uint8_t *)topaz_gpu_pool_cached(pa) : NULL;
		if (va == NULL) {
			LOG("pano pipe: no pool memory for buffer %d", i);
			return false;
		}
		if (i < 2) {
			s_pp.dpa[i] = pa;
			s_pp.dva[i] = va;
		} else {
			s_pp.opa = pa;
			s_pp.ova = va;
		}
	}
	s_pp.lock = IOLockAlloc();
	return s_pp.lock != NULL;
}

/* B: the CPP from developed buffer k into the CPP's buffer, then enlarged into the surface */
static bool
isp_pp_out(uint32_t k, const uint32_t geo[7], uint8_t *dv, const struct sweet_surface_plane *yp, const struct sweet_surface_plane *cp)
{
	const uint32_t w = geo[0], h = geo[1], st0 = geo[2], x = geo[3], y = geo[4], at = geo[5], uw = geo[6], n = w * h;
	const uint32_t st[2] = { st0, w };
	const uint64_t pl[4] = { s_pp.dpa[k] + (uint64_t)y * st0 + x, s_pp.dpa[k] + at + (uint64_t)(y / 2) * st0 + x, s_pp.opa,
		                 s_pp.opa + n };
	sweet_dcache_flush((vm_offset_t)s_pp.ova, n * 3 / 2);
	static uint32_t pct[3];
	if (pct[1] == 0) {
		pct[0] = 50;
		pct[1] = 200;
		pct[2] = 150;
		PE_parse_boot_argn("lv_cpp_sty", &pct[0], sizeof(pct[0]));
		PE_parse_boot_argn("lv_cpp_stb", &pct[1], sizeof(pct[1]));
		PE_parse_boot_argn("lv_cpp_str", &pct[2], sizeof(pct[2]));
	}
	isp_cpp_take();                         /* the strengths are the CPP's too: set and put back inside */
	lv_cam_cpp_strength(pct[0], pct[1], pct[2]);
	const bool ok = s_cpp_begin_raw(pl, st, w, h, s_cam_dg) && s_cpp_end_raw();
	lv_cam_cpp_strength(100, 100, 100);
	isp_cpp_give();
	const uint8_t *p;
	uint32_t ps;
	if (ok) {
		sweet_dcache_flush((vm_offset_t)s_pp.ova, n * 3 / 2);
		p = s_pp.ova;
		ps = w;
	} else {                                /* without the noise reduction */
		p = s_pp.dva[k] + (uint64_t)y * st0 + x;
		ps = st0;
	}
	const uint32_t W = yp->width & ~1u, H = yp->height & ~1u;
	const uint32_t g[8] = { ps, ps, uw, h, yp->bytesPerRow, cp->bytesPerRow, W, H };
	const uint32_t ux = ((w - uw) / 2) & ~1u;
	const uint8_t *pc = ok ? p + n : s_pp.dva[k] + at + (uint64_t)(y / 2) * st0 + x;
	if (!isp_fit(p + ux, pc + ux, dv + yp->offset, dv + cp->offset, g)) {
		return false;
	}
	sweet_dcache_flush((vm_offset_t)(dv + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	return true;
}

/* A: the frame developed into buffer job, its darks faded */
static void
isp_pp_work(thread_call_param_t, thread_call_param_t)
{
	const uint64_t t0 = mach_absolute_time();
	const uint32_t k = s_pp.job, at = s_pp.at, len = s_pp.at + s_pp.stride * s_pp.oh / 2;
	sweet_dcache_flush((vm_offset_t)s_pp.dva[k], len);
	bool ok = lv_cam_develop(s_pp.raw, s_pp.dpa[k], s_pp.dpa[k] + at, s_pp.a, s_isp_m);
	sweet_dcache_flush((vm_offset_t)s_pp.dva[k], len);
	if (ok) {
		isp_darkfade(s_pp.dva[k], s_pp.dva[k] + at, s_pp.stride, s_pp.oh, true);
		sweet_dcache_flush((vm_offset_t)s_pp.dva[k], len);
	}
	s_pp.a_sum += mach_absolute_time() - t0;
	IOLockLock(s_pp.lock);
	s_pp.state = ok ? 2 : 3;
	IOLockWakeup(s_pp.lock, (event_t)&s_pp.state, false);
	IOLockUnlock(s_pp.lock);
}

/* B on its thread: the frame before into the surface the tick sends */
static void
isp_pp_bwork(thread_call_param_t, thread_call_param_t)
{
	const uint64_t t0 = mach_absolute_time();
	isp_cpp_take();                         /* the CPP first for B, then the tick goes on to the preview */
	IOLockLock(s_pp.lock);
	s_pp.bcpp = 1;
	IOLockWakeup(s_pp.lock, (event_t)&s_pp.bcpp, false);
	IOLockUnlock(s_pp.lock);
	const bool ok = isp_pp_out(s_pp.bjob, s_pp.geo, s_pp.dv, s_pp.yp, s_pp.cp);
	s_pp.b_sum += mach_absolute_time() - t0;
	IOLockLock(s_pp.lock);
	s_pp.bstate = ok ? 2 : 3;
	IOLockWakeup(s_pp.lock, (event_t)&s_pp.bstate, false);
	IOLockUnlock(s_pp.lock);
}

/* until *st is not 1; its last value, then 0 */
static uint32_t
isp_pp_wait(volatile uint32_t *st)
{
	if (s_pp.lock == NULL || *st == 0) {
		return 0;
	}
	IOLockLock(s_pp.lock);
	while (*st == 1) {
		IOLockSleep(s_pp.lock, (event_t)st, THREAD_UNINT);
	}
	const uint32_t v = *st;
	*st = 0;
	IOLockUnlock(s_pp.lock);
	return v;
}

/* the tick, before it sends the frame: B done */
static void
isp_pp_finish(void)
{
	if (s_pp.bsurf == NULL) {
		return;
	}
	const uint64_t t0 = mach_absolute_time();
	(void)isp_pp_wait(&s_pp.bstate);
	s_pp.w_sum += mach_absolute_time() - t0;
	sweet_surface_touch(s_pp.bsurf);
	s_pp.bsurf->release();
	s_pp.bsurf = NULL;
}

static bool
isp_develop_pipe(SweetSurface *s, uint64_t raw, const uint32_t g[8], const uint32_t a[7], uint32_t w, uint32_t h, uint32_t uw,
    uint32_t at, uint32_t oh)
{
	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	uint8_t *dv = (uint8_t *)s->kernelAddress();
	if (dv == NULL) {
		return false;
	}
	if (s_pp.tc == NULL) {
		s_pp.tc = thread_call_allocate_with_options(isp_pp_work, NULL, THREAD_CALL_PRIORITY_HIGH, THREAD_CALL_OPTIONS_ONCE);
		s_pp.tcb = thread_call_allocate_with_options(isp_pp_bwork, NULL, THREAD_CALL_PRIORITY_HIGH, THREAD_CALL_OPTIONS_ONCE);
		if (s_pp.tc == NULL || s_pp.tcb == NULL) {
			return false;
		}
		s_band_mx = IOLockAlloc();      /* from now on one band job at a time */
		s_cpp_mx = IOLockAlloc();       /* and one CPP job */
	}
	isp_pp_finish();                        /* (a B the tick did not wait for) */
	const uint64_t t0 = mach_absolute_time();
	/* the A of the last tick: its frame is the one this tick gives */
	const bool had = isp_pp_wait(&s_pp.state) == 2;
	uint64_t gap = 0;
	absolutetime_to_nanoseconds(t0 - s_pp.last, &gap);
	const bool prev = had && s_pp.last != 0 && gap < 300000000ull;  /* not one of a stream before */
	if (prev) {
		memcpy(s_pp.geo, s_pp.geo_next, sizeof(s_pp.geo));
	}
	s_pp.last = t0;
	s_pp.w_sum += mach_absolute_time() - t0;
	/* A of this frame on its thread, into buffer k */
	const uint32_t k = s_pp.cur;
	const uint32_t geo[7] = { w, h, g[0], g[4], g[5], at, uw };
	memcpy(s_pp.geo_next, geo, sizeof(geo));
	s_pp.job = k;
	s_pp.raw = raw;
	memcpy(s_pp.a, a, sizeof(s_pp.a));
	s_pp.at = at;
	s_pp.oh = oh;
	s_pp.stride = g[0];
	s_pp.state = 1;
	thread_call_enter(s_pp.tc);
	bool out = true;
	if (prev) {                             /* B of the frame before (buffer k ^ 1) on its thread; the tick waits before it sends */
		s_pp.bjob = k ^ 1;
		s_pp.dv = dv;
		s_pp.yp = yp;
		s_pp.cp = cp;
		s_pp.bsurf = s;
		s->retain();
		s_pp.bstate = 1;
		s_pp.bcpp = 0;
		thread_call_enter(s_pp.tcb);
		IOLockLock(s_pp.lock);          /* until B has the CPP: its job before the preview's */
		while (s_pp.bcpp == 0) {
			IOLockSleep(s_pp.lock, (event_t)&s_pp.bcpp, THREAD_UNINT);
		}
		IOLockUnlock(s_pp.lock);
	} else {                                /* the first one: this frame, in line; the next tick gives it once more */
		const uint64_t b0 = mach_absolute_time();
		out = isp_pp_wait(&s_pp.state) == 2 && isp_pp_out(k, geo, dv, yp, cp);
		s_pp.b_sum += mach_absolute_time() - b0;
		if (out) {
			s_pp.state = 2;
			sweet_surface_touch(s);
		}
	}
	s_pp.cur = k ^ 1;
	if (++s_pp.n == 60) {
		uint64_t us[3];
		absolutetime_to_nanoseconds(s_pp.a_sum, &us[0]);
		absolutetime_to_nanoseconds(s_pp.b_sum, &us[1]);
		absolutetime_to_nanoseconds(s_pp.w_sum, &us[2]);
		LOG("pano pipe (60 frames): develop %llu, noise reduction + enlargement %llu (both beside), the tick waited %llu us a frame",
		    us[0] / 60000, us[1] / 60000, us[2] / 60000);
		s_pp.a_sum = s_pp.b_sum = s_pp.w_sum = 0;
		s_pp.n = 0;
	}
	return out;
}

static bool
isp_develop_still(SweetSurface *s, uint64_t raw, const uint32_t g0[8], bool rot)
{''')
sub('''	const uint32_t a[7] = { g[0], g[1], g[2], g[0], s_cam_wb_r, s_cam_wb_b, g[3] };
	uint8_t *p = (uint8_t *)(uintptr_t)s_cpp_va[1];
	const uint64_t t0 = mach_absolute_time();
''', '''	const uint32_t a[7] = { g[0], g[1], g[2], g[0], s_cam_wb_r, s_cam_wb_b, g[3] };
	/* lavender (mk_panopipe.py) */
	static bool parsed;
	if (!parsed) {
		parsed = true;
		(void)PE_parse_boot_argn("lv_pano_pipe", &s_pano_pipe, sizeof(s_pano_pipe));
	}
	if (s_still_stream && s_pano_pipe && !rot && lv_cam_cpp_enabled() && (g[4] & 15) == 0 && (g[0] & 15) == 0 && (g[5] & 1) == 0 &&
	    at + g[0] * oh / 2 <= ISP_CPP_BUF && w * h * 3 / 2 <= ISP_CPP_BUF && isp_pp_bufs()) {
		return isp_develop_pipe(s, raw, g, a, w, h, uw, at, oh);
	}
	uint8_t *p = (uint8_t *)(uintptr_t)s_cpp_va[1];
	const uint64_t t0 = mach_absolute_time();
''')
sub('''		OSSafeReleaseNULL(si);
		OSSafeReleaseNULL(sm);
		OSAsyncReference64 ref;
''', '''		isp_pp_finish();                /* lavender (mk_panopipe.py) B into si done */
		OSSafeReleaseNULL(si);
		OSSafeReleaseNULL(sm);
		OSAsyncReference64 ref;
''')
sub('''			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
''', '''			s_still_stream = bi.pool == po + 1;     /* lavender (mk_panopipe.py) */
			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
			s_still_stream = false;
''')
sub('''isp_fit_run(void)
{
	const uint32_t workers = s_band_threads;
	s_fit.on = true;
	s_job.bands = MIN(workers + 1, 8);
''', '''isp_fit_run(void)
{
	const uint32_t workers = s_band_threads;
	if (s_band_mx != NULL) {
		IOLockLock(s_band_mx);          /* lavender (mk_panopipe.py) */
	}
	const uint32_t bands_was = s_job.bands;
	s_fit.on = true;
	s_job.bands = MIN(workers + 1, 8);
''')
sub('''	IOLockUnlock(s_band_lock);
	s_fit.on = false;
	return true;
}
''', '''	IOLockUnlock(s_band_lock);
	s_fit.on = false;
	s_job.bands = bands_was;
	if (s_band_mx != NULL) {
		IOLockUnlock(s_band_mx);
	}
	return true;
}
''')
sub('''	uint32_t workers = hw ? 0 : s_band_threads;
	if (workers != 0) {
		s_job_done = 0;
''', '''	uint32_t workers = hw ? 0 : s_band_threads;
	const bool band_mx = s_band_mx != NULL && !hw;  /* lavender (mk_panopipe.py) */
	if (band_mx) {
		IOLockLock(s_band_mx);
	}
	if (workers != 0) {
		s_job_done = 0;
''')
sub('''		IOLockUnlock(s_band_lock);
	}
	OSMemoryBarrier();
	uint64_t ysum = 0, asum = 0, asumY = 0, an = 0, gsum = 0, gn = 0;
''', '''		IOLockUnlock(s_band_lock);
	}
	if (band_mx) {
		IOLockUnlock(s_band_mx);
	}
	OSMemoryBarrier();
	uint64_t ysum = 0, asum = 0, asumY = 0, an = 0, gsum = 0, gn = 0;
''')
open(p, 'w', newline='\n').write(s)
print('mk_panopipe: ok')
