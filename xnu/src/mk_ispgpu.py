r"""lavender: the camera frames' conversion on the GPU (patch 1454), kernel side.

The raw-to-4:2:0 conversion on the CPU costs ~48 ms of CPU a 1080p frame: at the sensor's 120 frames/s it takes
every core (runs hf1214a-f). Now, with boot-arg lv_isp_gpu=1, a helper thread in mediaserverd (LVMetal, built
into the userland: LVIspGPU.m) converts each frame on the Adreno:
  - the raw buffers are GPU-pool memory, each published once as an 8-bit surface the GPU imports
    (sweet_surface_create_pool_view) - 2048 bytes a row, whatever the frame's lines are (the VFE writes the frame
    as one stream of 2504-byte lines, no multiple of the GPU's 64-byte pitch): the shader finds a raw byte by its
    address;
  - the frame tick still runs the CPU bands, but only for the statistics (every 4th row, no output: AE, AWB, AF
    as before) and then posts a job: the raw surface, the crop, the colour tables of this frame and the output
    surfaces with their planes; the helper takes it with selector 90 (blocks up to a second) and answers with
    selector 91;
  - an answer within lv_isp_gpu_wait_ms (default 40) completes the frame (the CPU's cache lines of the outputs
    are dropped, the surfaces get a new seed); no answer: the CPU converts the frame as before, and after three
    misses in a row the GPU path stops until the next camera start.
lv_isp_gpu=2: the frame goes to H10ISP with the next tick instead (the GPU's time overlaps the wait for the
sensor's next frame: one frame later, more frames a second). Without the boot-arg, or without the helper,
nothing changes.

usage: python mk_ispgpu.py XNU_TREE
"""
import sys

tree = sys.argv[1]
S = {}


def load(p):
    S[p] = open(f'{tree}/{p}', newline='').read()


def sub(p, old, new, n=1):
    assert S[p].count(old) == n, (p, old[:80], S[p].count(old))
    S[p] = S[p].replace(old, new)


cam = 'bsd/dev/sweet_cam.c'
isp = 'iokit/Kernel/arm/LavenderIsp.cpp'
ssc = 'iokit/Kernel/arm/SweetSurface.cpp'
ssh = 'iokit/Kernel/arm/SweetSurface.h'
for p in (cam, isp, ssc, ssh):
    load(p)

# ---------------------------------------------------------------- SweetSurface: a view of GPU-pool memory
sub(ssh, '''SweetSurface *sweet_surface_create_physical(uint64_t phys, uint32_t width,
    uint32_t height, uint32_t bytesPerRow, uint32_t pixelFormat);''', '''SweetSurface *sweet_surface_create_physical(uint64_t phys, uint32_t width,
    uint32_t height, uint32_t bytesPerRow, uint32_t pixelFormat);

/*
 * lavender (mk_ispgpu.py): GPU-pool memory someone else owns (the camera's raw buffers) as a surface the GPU
 * imports as it is; the memory is not given back when the surface goes.
 */
SweetSurface *sweet_surface_create_pool_view(uint64_t pa, uint32_t width, uint32_t height, uint32_t bytesPerRow,
    uint32_t bytesPerElement, uint32_t pixelFormat);''')

sub(ssc, '''	if (gpuPool && memory != NULL) {
		OSSafeReleaseNULL(memory);
		topaz_gpu_pool_free(scanoutPhys, poolSize);
	}''', '''	if (gpuPool && memory != NULL) {
		OSSafeReleaseNULL(memory);
		if (poolSize != 0) {                    /* (mk_ispgpu.py) a pool view owns no memory */
			topaz_gpu_pool_free(scanoutPhys, poolSize);
		}
	}''')

sub(ssc, '''mach_port_name_t
sweet_surface_port_in_task(SweetSurface *s, task_t task)''', '''/* lavender (mk_ispgpu.py) */
SweetSurface *
sweet_surface_create_pool_view(uint64_t pa, uint32_t width, uint32_t height, uint32_t bytesPerRow,
    uint32_t bytesPerElement, uint32_t pixelFormat)
{
	SweetSurface *s = sweet_surface_alloc();
	if (s == NULL) {
		return NULL;
	}
	s->width = width;
	s->height = height;
	s->bytesPerRow = bytesPerRow;
	s->bytesPerElement = (uint16_t)bytesPerElement;
	s->elementWidth = s->elementHeight = 1;
	s->pixelFormat = pixelFormat;
	s->allocSize = (uint32_t)sweet_round_upage((uint64_t)bytesPerRow * height);
	s->memory = topaz_gpu_pool_md(pa, s->allocSize);
	s->gpuPool = true;
	s->poolSize = 0;
	s->scanoutPhys = pa;
	s->mapCache = kIOMapDefaultCache;
	if (s->memory == NULL || !sweet_surface_publish(s)) {
		s->release();
		return NULL;
	}
	return s;
}

mach_port_name_t
sweet_surface_port_in_task(SweetSurface *s, task_t task)''')

# ---------------------------------------------------------------- sweet_cam.c: GPU-friendly raw buffers
sub(cam, '''		uint64_t pa = 0;
		void *va = topaz_pool_alloc(RDI_BUF, &pa);       /* zeroed, Normal NC, below 4 GB; kept */''',
    '''		uint64_t pa = 0;
		/* lavender (mk_ispgpu.py): from the GPU pool like the others (the GPU reads the raw buffers) */
		void *va = NULL;
		pa = topaz_gpu_pool_alloc(RDI_BUF, &va);
		if (pa == 0 || va == NULL || pa + RDI_BUF > 0xC0000000ull) {
			if (pa != 0) {
				printf("LV CAM: rdi: GPU pool memory at 0x%llx for buffer 0: not used\\n", pa);
			}
			pa = 0;
			va = topaz_pool_alloc(RDI_BUF, &pa);       /* zeroed, Normal NC, below 4 GB; kept */
		}''')

# ---------------------------------------------------------------- LavenderIsp.cpp
sub(isp, '''	uint8_t *va2;                           /* lavender (mk_ispdual.py): a second image of the same size and format */''',
    '''	uint32_t rx0, rwu;                      /* lavender (mk_ispgpu.py): the raw columns used */
	uint32_t step, nowrite;                 /* (mk_ispgpu.py) every step-th row; statistics only */
	uint8_t *va2;                           /* lavender (mk_ispdual.py): a second image of the same size and format */''')

sub(isp, '''static uint32_t s_cam_dual = 1;''', '''static uint32_t s_cam_dual = 1;
/*
 * lavender (mk_ispgpu.py): a frame for the GPU helper in mediaserverd (userland/metal/LVIspGPU.m has the same
 * layout). Planes: offsets from the start of the surface's memory.
 */
struct lv_isp_gpujob {
	uint32_t magic, seq;
	uint32_t raw_sid, raw_w, raw_h, raw_bpr;        /* the raw buffer's surface (raw_w x raw_h bytes), the frame's line */
	uint32_t rx0, rwu, ry0, rhu, front, full, W, H, nout, raw_lines;
	struct {
		uint32_t sid, yoff, ybpr, coff, cbpr, pad;
		uint64_t pa;                            /* (the helper keeps its imports by id and memory) */
	} out[2];
	uint64_t raw_pa;
	uint8_t lut[3][1024];
};
#define LV_ISP_GPUJOB_MAGIC 0x4c564a31          /* 'LVJ1' */
static uint32_t s_gpu_on, s_gpu_wait_ms = 40;
static IOLock *s_gpu_lock;
static struct lv_isp_gpujob s_gpu_job;
static uint32_t s_gpu_posted, s_gpu_taken, s_gpu_done, s_gpu_result, s_gpu_seq, s_gpu_miss, s_gpu_n, s_gpu_fb;
static uint64_t s_gpu_alive, s_gpu_us;
static struct {
	uint64_t pa;
	SweetSurface *s;
} s_gpu_raw[8];''')

# the bands: row step and statistics only
sub(isp, '''	uint32_t y0 = s_band_y[k], y1 = s_band_y[k + 1];      /* (mk_ispebands.py) */''',
    '''	uint32_t y0 = s_band_y[k], y1 = s_band_y[k + 1];      /* (mk_ispebands.py) */
	const uint32_t step = s_job.step ? s_job.step : 1;      /* (mk_ispgpu.py) */
	uint32_t rows = 0;''')
sub(isp, '''	for (uint32_t y = y0; y < y1; y++) {
		uint32_t ry = (s_job.ry0''', '''	for (uint32_t y = (y0 + step - 1) / step * step; y < y1; y += step) {
		rows++;
		uint32_t ry = (s_job.ry0''')
sub(isp, '''		memcpy(yout, yo, W);
		if (cout != NULL) {
			memcpy(cout, co, W);
		}
		if (s_job.va2 != NULL) {''', '''		if (!s_job.nowrite) {                   /* (mk_ispgpu.py) */
			memcpy(yout, yo, W);
			if (cout != NULL) {
				memcpy(cout, co, W);
			}
		}
		if (s_job.va2 != NULL && !s_job.nowrite) {''')
sub(isp, '''	s_band_out[k].ysum = ysum;''', '''	s_band_out[k].ysum = ysum * step;      /* (mk_ispgpu.py) as if every row */''')
sub(isp, '''	s_band_out[k].gn = (uint64_t)(y1 - y0) * W;''', '''	s_band_out[k].gn = (uint64_t)rows * W;''')

# fill: the crop kept, no second image and no flush in a statistics-only pass
sub(isp, '''	s_job.ry0 = ry0;                        /* (mk_ispvideo.py) */''', '''	s_job.ry0 = ry0;                        /* (mk_ispvideo.py) */
	s_job.rx0 = rx0;                        /* (mk_ispgpu.py) */
	s_job.rwu = rwu;''')
sub(isp, '''	if (s_twin != NULL && s_twin != s && s_twin->planeCount >= 2''', '''	if (!s_job.nowrite && s_twin != NULL && s_twin != s && s_twin->planeCount >= 2''')
sub(isp, '''	sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	sweet_surface_touch(s);
	if (s_job.va2 != NULL) {                        /* (mk_ispdual.py) */''', '''	if (!s_job.nowrite) {                           /* (mk_ispgpu.py) the GPU writes this frame */
		sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height -
		    yp->offset));
		sweet_surface_touch(s);
	}
	if (s_job.va2 != NULL) {                        /* (mk_ispdual.py) */''')

# the GPU path

sub(isp, '''/* (mk_ispstill.py) one image of pool pi and one metadata buffer of pool pm out of the queue */''', '''/*
 * lavender (mk_ispgpu.py): the frame through the GPU helper. The CPU bands make the statistics only (every 4th
 * row), then the job goes out; its answer is waited for in the same tick (lv_isp_gpu=1) or in the next one
 * (lv_isp_gpu=2, the frame goes to H10ISP then).
 */
static bool
isp_gpu_plane_ok(SweetSurface *s)
{
	return s != NULL && s->planeCount >= 2 && (s->pixelFormat == 0x34323076 || s->pixelFormat == 0x34323066) &&
	       (s->planes[0].bytesPerRow & 63) == 0 && (s->planes[1].bytesPerRow & 63) == 0 && s->planes[0].width <= 4096 &&
	       s->gpuPool;
}

/* the frame out with the helper (lv_isp_gpu=2: done with the next tick) */
static struct {
	bool active, two;
	uint32_t seq, nout;
	uint64_t t0;
	SweetSurface *o[2];
} s_gpu_pend;
static uint32_t s_gpu_sess_n;

/* the statistics on the CPU, then the job to the helper. False: the caller converts on the CPU. */
static bool
isp_gpu_post(SweetSurface *si, SweetSurface *s2, int *mean_out)
{
	uint64_t now = mach_absolute_time(), ns = 0;
	if (!s_gpu_on || s_gpu_lock == NULL || s_gpu_alive == 0 || s_gpu_pend.active) {
		return false;
	}
	absolutetime_to_nanoseconds(now - s_gpu_alive, &ns);
	if (ns > 3000000000ull || !isp_gpu_plane_ok(si)) {
		return false;                           /* no helper waiting lately, or outputs the GPU cannot take */
	}
	bool two = s2 != NULL && isp_gpu_plane_ok(s2) && s2->pixelFormat == si->pixelFormat &&
	    s2->planes[0].width == si->planes[0].width && s2->planes[0].height == si->planes[0].height;
	if (s2 != NULL && !two) {
		return false;
	}
	s_job.step = 4;
	s_job.nowrite = 1;
	int mean = isp_fill_camera(si);
	s_job.step = 0;
	s_job.nowrite = 0;
	uint64_t rpa = lv_cam_live_pa();
	if (mean < 0 || rpa == 0) {
		return false;
	}
	/* the raw buffer's surface, made once: 2048-byte rows over the whole frame */
	const uint32_t raw_rows = (uint32_t)(((uint64_t)s_job.rs * s_job.rh + 2047) / 2048);
	SweetSurface *rs = NULL;
	for (unsigned i = 0; i < 8 && rs == NULL; i++) {
		if (s_gpu_raw[i].pa == rpa && s_gpu_raw[i].s != NULL && s_gpu_raw[i].s->height == raw_rows) {
			rs = s_gpu_raw[i].s;
		} else if (s_gpu_raw[i].pa == 0) {
			rs = sweet_surface_create_pool_view(rpa, 2048, raw_rows, 2048, 1, 0x4c303038);       /* L008 */
			if (rs == NULL) {
				return false;
			}
			s_gpu_raw[i].pa = rpa;
			s_gpu_raw[i].s = rs;
			LOG("gpu: raw buffer %#llx as surface %u (2048 x %u bytes; lines of %u)", rpa, rs->id, raw_rows, s_job.rs);
		}
	}
	if (rs == NULL || raw_rows > 4096) {
		return false;
	}
	struct lv_isp_gpujob *j = &s_gpu_job;
	IOLockLock(s_gpu_lock);
	bzero(j, sizeof(*j));
	j->magic = LV_ISP_GPUJOB_MAGIC;
	j->seq = ++s_gpu_seq;
	j->raw_sid = rs->id;
	j->raw_w = 2048;
	j->raw_h = raw_rows;
	j->raw_bpr = s_job.rs;
	j->raw_lines = s_job.rh;
	j->raw_pa = rpa;
	j->rx0 = s_job.rx0;
	j->rwu = s_job.rwu;
	j->ry0 = s_job.ry0;
	j->rhu = s_job.rhu;
	j->front = s_job.front;
	j->full = s_job.full;
	j->W = s_job.W;
	j->H = s_job.H;
	j->nout = two ? 2 : 1;
	s_gpu_pend.o[0] = si;
	s_gpu_pend.o[1] = two ? s2 : NULL;
	for (unsigned i = 0; i < j->nout; i++) {
		j->out[i].sid = s_gpu_pend.o[i]->id;
		j->out[i].yoff = s_gpu_pend.o[i]->planes[0].offset;
		j->out[i].ybpr = s_gpu_pend.o[i]->planes[0].bytesPerRow;
		j->out[i].coff = s_gpu_pend.o[i]->planes[1].offset;
		j->out[i].cbpr = s_gpu_pend.o[i]->planes[1].bytesPerRow;
		j->out[i].pa = s_gpu_pend.o[i]->scanoutPhys;
	}
	memcpy(j->lut, s_lut, sizeof(j->lut));
	s_gpu_pend.active = true;
	s_gpu_pend.two = two;
	s_gpu_pend.seq = j->seq;
	s_gpu_pend.nout = j->nout;
	s_gpu_pend.t0 = now;
	s_gpu_posted++;
	IOLockWakeup(s_gpu_lock, (void *)&s_gpu_posted, false);
	IOLockUnlock(s_gpu_lock);
	*mean_out = mean;
	return true;
}

/*
 * The answer for the frame out, waited for until lv_isp_gpu_wait_ms after it went out (+ extra_ms). True: the
 * GPU wrote it (*twin: the second image too). False: the caller converts on the CPU; three of those in a row (30
 * before the first answer of a camera start: the helper builds its shader then) and the GPU path stops until the
 * next camera start.
 */
static bool
isp_gpu_complete(uint32_t extra_ms, bool *twin)
{
	if (!s_gpu_pend.active) {
		return false;
	}
	s_gpu_pend.active = false;
	const uint32_t seq = s_gpu_pend.seq;
	uint64_t deadline = 0;
	nanoseconds_to_absolutetime((uint64_t)(s_gpu_wait_ms + extra_ms) * 1000000ull, &deadline);
	deadline += s_gpu_pend.t0;
	IOLockLock(s_gpu_lock);
	while (s_gpu_done != seq) {
		if (IOLockSleepDeadline(s_gpu_lock, (void *)&s_gpu_done, deadline, THREAD_UNINT) == THREAD_TIMED_OUT) {
			break;
		}
	}
	bool ok = s_gpu_done == seq && s_gpu_result == 0;
	if (!ok && s_gpu_taken != s_gpu_posted) {
		s_gpu_taken = s_gpu_posted;             /* (not taken: gone) */
	}
	IOLockUnlock(s_gpu_lock);
	uint64_t us = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - s_gpu_pend.t0, &us);
	s_gpu_us += us / 1000;
	if (!ok) {
		s_gpu_fb++;
		if (++s_gpu_miss >= (s_gpu_sess_n != 0 ? 3u : 30u) && s_gpu_on != 0) {
			s_gpu_on = 0;
			LOG("gpu: no answer for frame %u (result %#x) %u times in a row: the CPU converts until the next camera start",
			    seq, s_gpu_result, s_gpu_miss);
		}
		return false;
	}
	s_gpu_miss = 0;
	s_gpu_sess_n++;
	/* what the CPU's cache may hold of the outputs is stale now (the lines are clean: drop them) */
	for (unsigned i = 0; i < s_gpu_pend.nout; i++) {
		SweetSurface *o = s_gpu_pend.o[i];
		uint8_t *va = (uint8_t *)o->kernelAddress();
		if (va != NULL) {
			const struct sweet_surface_plane *yp = &o->planes[0], *cp = &o->planes[1];
			sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height -
			    yp->offset));
		}
		sweet_surface_touch(o);
	}
	*twin = s_gpu_pend.two;
	if (++s_gpu_n % 300 == 1) {
		LOG("gpu: frame %u converted by the helper (%u so far, %u by the CPU instead), %llu us a frame from the job out",
		    seq, s_gpu_n, s_gpu_fb, s_gpu_us / s_gpu_n);
	}
	return true;
}

/* lv_isp_gpu=1: the job out and its answer waited for in the same tick */
static bool
isp_gpu_convert(SweetSurface *si, SweetSurface *s2, int *mean_out, bool *twin)
{
	return isp_gpu_post(si, s2, mean_out) && isp_gpu_complete(0, twin);
}

/* sel 90: the helper waits for a job (a second at most); sel 91: its answer (seq, result) */
static void
isp_gpu_lock_make(void)
{
	if (s_gpu_lock == NULL) {
		IOLock *l = IOLockAlloc();
		if (!OSCompareAndSwapPtr(NULL, l, &s_gpu_lock)) {
			IOLockFree(l);
		}
	}
}

static IOReturn
isp_gpu_wait(IOExternalMethodArguments *args)
{
	isp_gpu_lock_make();
	if (s_gpu_lock == NULL || args->structureOutput == NULL || args->structureOutputSize < sizeof(struct lv_isp_gpujob)) {
		return kIOReturnBadArgument;
	}
	IOLockLock(s_gpu_lock);
	s_gpu_alive = mach_absolute_time();
	uint64_t deadline = 0;
	clock_interval_to_deadline(1000, kMillisecondScale, &deadline);
	while (s_gpu_taken == s_gpu_posted) {
		if (IOLockSleepDeadline(s_gpu_lock, (void *)&s_gpu_posted, deadline, THREAD_UNINT) == THREAD_TIMED_OUT) {
			break;
		}
	}
	IOReturn r = kIOReturnTimeout;
	if (s_gpu_taken != s_gpu_posted) {
		s_gpu_taken = s_gpu_posted;
		memcpy(args->structureOutput, &s_gpu_job, sizeof(s_gpu_job));
		args->structureOutputSize = sizeof(s_gpu_job);
		r = kIOReturnSuccess;
	}
	s_gpu_alive = mach_absolute_time();
	IOLockUnlock(s_gpu_lock);
	return r;
}

static IOReturn
isp_gpu_answer(IOExternalMethodArguments *args)
{
	if (s_gpu_lock == NULL || args->scalarInputCount < 2) {
		return kIOReturnBadArgument;
	}
	IOLockLock(s_gpu_lock);
	s_gpu_result = (uint32_t)args->scalarInput[1];
	s_gpu_done = (uint32_t)args->scalarInput[0];
	IOLockWakeup(s_gpu_lock, (void *)&s_gpu_done, false);
	IOLockUnlock(s_gpu_lock);
	return kIOReturnSuccess;
}

/* (mk_ispstill.py) one image of pool pi and one metadata buffer of pool pm out of the queue */''')

sub(isp, '''	if (go) {
		uint32_t fno = ++s_isp_fno;
		uint64_t now = mach_absolute_time();
		SweetSurface *si = sweet_surface_copy(bi.sid), *sm = sweet_surface_copy(bm.sid);
		if (si != NULL) {
			/* lavender (mk_ispdual.py): the video image, filled by the same conversion when it can be */
			SweetSurface *s2d = two ? sweet_surface_copy(b2.sid) : NULL;
			s_twin = s_cam_dual ? s2d : NULL;
			s_twin_done = false;
			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
			s_twin = NULL;
			if (mean >= 0) {
				s_isp_mean = (uint32_t)mean;    /* (mk_ispmeta.py) the AE section's scene brightness */
			}
			if (s_isp_stamp) {
				now = mach_absolute_time();    /* lavender (mk_ispfast.py): the time the frame is ready */
			}
			if (mean >= 0) {
				isp_af_frame((uint32_t)mean);   /* (mk_af.py) */
			}
			if (two) {
				SweetSurface *s2 = s2d;         /* (mk_ispvideo.py) the second output; (mk_ispdual.py) done already? */
				if (s2 != NULL && !s_twin_done && (mean < 0 || isp_fill_camera(s2) < 0)) {
					isp_fill_pattern(s2, fno);
				}
			}
			OSSafeReleaseNULL(s2d);
			if (mean < 0) {
				isp_fill_pattern(si, fno);      /* (no camera frame yet: the pattern) */
			} else if (fno % 4 == 0) {
				/* (mk_camfast2.py) the sensor's exposure and gain from the linear level; a quarter of the way
				 * to the digital gain it leaves, x1..x64 */
				uint64_t want = lv_cam_live_ae(s_cam_lin16);
				want = (s_cam_dg * 3ull + want) / 4;
				s_cam_dg = (uint32_t)(want < 256 ? 256 : want > 16384 ? 16384 : want);
			}
		}
		uint8_t *m = sm != NULL ? (uint8_t *)sm->kernelAddress() : NULL;
		if (m != NULL) {
			memcpy(m + 4, &now, 8);
			memcpy(m + 0xc, &fno, 4);
			uint32_t mlen = isp_motion_fill(m, sm->allocSize, now, si != NULL ? si->width : 0,
			    si != NULL ? si->height : 0);       /* (mk_ispmotion.py, mk_ispmeta.py) */
			sweet_dcache_flush((vm_offset_t)m, mlen);
			sweet_surface_touch(sm);
		}
		OSSafeReleaseNULL(si);
		OSSafeReleaseNULL(sm);
		OSAsyncReference64 ref;
		bzero(ref, sizeof(ref));
		memcpy(ref, bi.ref, sizeof(uint64_t) * (bi.nref < kOSAsyncRef64Count ? bi.nref : kOSAsyncRef64Count));
		ref[kIOAsyncCalloutFuncIndex] = (io_user_reference_t)bi.cb;
		ref[kIOAsyncCalloutRefconIndex] = (io_user_reference_t)bi.refcon;
		io_user_reference_t a[5] = { fno, 0, bm.sid, bi.sid, two ? b2.sid : 0 };
		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
		if (++s_isp_sent <= 5 || s_isp_sent % 300 == 0) {
			LOG("t=%u frame %u: image %u (pool %u) metadata %u -> %#x; buffers given back %u, waiting %u", isp_ms(), fno, bi.sid,
			    bi.pool, bm.sid, r, s_isp_back, s_isp_nbuf);
		}
	}
''', '''	if (go) {
		/* lavender (mk_ispgpu.py): the frame as a record, sent by isp_out_send (now or with the next tick) */
		struct isp_out f;
		bzero(&f, sizeof(f));
		f.bi = bi;
		f.bm = bm;
		f.b2 = b2;
		f.two = two;
		f.fno = ++s_isp_fno;
		f.now = mach_absolute_time();
		f.mean = -1;
		f.si = sweet_surface_copy(bi.sid);
		f.sm = sweet_surface_copy(bm.sid);
		if (f.si != NULL) {
			/* lavender (mk_ispdual.py): the video image, filled by the same conversion when it can be */
			f.s2d = two ? sweet_surface_copy(b2.sid) : NULL;
			s_twin = s_cam_dual ? f.s2d : NULL;
			s_twin_done = false;
			/* (mk_ispgpu.py) the GPU helper converts the frame when it is there; lv_isp_gpu=2: the frame goes out
			 * with the next tick (the GPU's time overlaps the wait for the sensor's next frame) */
			const bool gpu = s_isp_frames == 2 && s_gpu_on != 0;
			if (gpu && s_gpu_on == 2 && isp_gpu_post(f.si, s_twin, &f.mean)) {
				s_twin = NULL;
				isp_out_stats(&f);
				s_gpu_frame = f;
				s_gpu_frame_on = true;
				isp_arm();
				return;
			}
			if (!(gpu && isp_gpu_convert(f.si, s_twin, &f.mean, &f.twin_done))) {
				f.mean = s_isp_frames == 2 ? isp_fill_camera(f.si) : -1;
				f.twin_done = s_twin_done;
			}
			s_twin = NULL;
			isp_out_stats(&f);
		}
		isp_out_send(&f);
	}
''')

sub(isp, '''/* lavender (mk_ispwait.py): lv_isp_wait = how long (ms) the first frame waits for the sensor's first one */''', '''/*
 * lavender (mk_ispgpu.py): a frame for H10ISP - its buffers, the images, the statistics' mean - sent by
 * isp_out_send: at once, or (lv_isp_gpu=2) with the next tick, when the GPU helper has written the images.
 */
struct isp_out {
	struct isp_buf bi, bm, b2;
	bool two, twin_done;
	uint32_t fno;
	int mean;
	uint64_t now;
	SweetSurface *si, *sm, *s2d;
};
static struct isp_out s_gpu_frame;
static bool s_gpu_frame_on;

/* what the statistics drive: the AE section's brightness, AF, the sensor's exposure */
static void
isp_out_stats(const struct isp_out *f)
{
	if (f->mean < 0) {
		return;
	}
	s_isp_mean = (uint32_t)f->mean;         /* (mk_ispmeta.py) the AE section's scene brightness */
	isp_af_frame((uint32_t)f->mean);        /* (mk_af.py) */
	if (f->fno % 4 == 0) {
		/* (mk_camfast2.py) the sensor's exposure and gain from the linear level; a quarter of the way
		 * to the digital gain it leaves, x1..x64 */
		uint64_t want = lv_cam_live_ae(s_cam_lin16);
		want = (s_cam_dg * 3ull + want) / 4;
		s_cam_dg = (uint32_t)(want < 256 ? 256 : want > 16384 ? 16384 : want);
	}
}

static void
isp_out_send(struct isp_out *f)
{
	const uint32_t fno = f->fno;
	if (f->si != NULL) {
		if (s_isp_stamp) {
			f->now = mach_absolute_time();  /* lavender (mk_ispfast.py): the time the frame is ready */
		}
		if (f->two) {
			SweetSurface *s2 = f->s2d;      /* (mk_ispvideo.py) the second output; (mk_ispdual.py) done already? */
			if (s2 != NULL && !f->twin_done && (f->mean < 0 || isp_fill_camera(s2) < 0)) {
				isp_fill_pattern(s2, fno);
			}
		}
		if (f->mean < 0) {
			isp_fill_pattern(f->si, fno);   /* (no camera frame yet: the pattern) */
		}
	}
	OSSafeReleaseNULL(f->s2d);
	SweetSurface *si = f->si, *sm = f->sm;
	uint8_t *m = sm != NULL ? (uint8_t *)sm->kernelAddress() : NULL;
	if (m != NULL) {
		memcpy(m + 4, &f->now, 8);
		memcpy(m + 0xc, &fno, 4);
		uint32_t mlen = isp_motion_fill(m, sm->allocSize, f->now, si != NULL ? si->width : 0,
		    si != NULL ? si->height : 0);       /* (mk_ispmotion.py, mk_ispmeta.py) */
		sweet_dcache_flush((vm_offset_t)m, mlen);
		sweet_surface_touch(sm);
	}
	OSSafeReleaseNULL(f->si);
	OSSafeReleaseNULL(f->sm);
	OSAsyncReference64 ref;
	bzero(ref, sizeof(ref));
	memcpy(ref, f->bi.ref, sizeof(uint64_t) * (f->bi.nref < kOSAsyncRef64Count ? f->bi.nref : kOSAsyncRef64Count));
	ref[kIOAsyncCalloutFuncIndex] = (io_user_reference_t)f->bi.cb;
	ref[kIOAsyncCalloutRefconIndex] = (io_user_reference_t)f->bi.refcon;
	io_user_reference_t a[5] = { fno, 0, f->bm.sid, f->bi.sid, f->two ? f->b2.sid : 0 };
	IOReturn r = isp_send_async(ref, a, f->two ? 5 : 4);       /* (mk_ispvideo.py) */
	if (++s_isp_sent <= 5 || s_isp_sent % 300 == 0) {
		LOG("t=%u frame %u: image %u (pool %u) metadata %u -> %#x; buffers given back %u, waiting %u", isp_ms(), fno, f->bi.sid,
		    f->bi.pool, f->bm.sid, r, s_isp_back, s_isp_nbuf);
	}
}

/*
 * (lv_isp_gpu=2) the frame the helper has: its answer, then out to H10ISP (send) - or, the camera stopped, only
 * waited for (a GPU still writing into buffers H10ISP gave back would write into memory used again).
 */
static void
isp_gpu_frame_finish(bool send)
{
	if (!s_gpu_frame_on) {
		return;
	}
	struct isp_out f = s_gpu_frame;
	s_gpu_frame_on = false;
	bool twin = false;
	if (isp_gpu_complete(send ? 0 : 500, &twin)) {
		f.twin_done = twin;
	} else if (send && f.si != NULL) {
		s_twin = s_cam_dual ? f.s2d : NULL;     /* no answer in time: the CPU converts (the newest raw frame) */
		s_twin_done = false;
		int mean = isp_fill_camera(f.si);
		f.twin_done = s_twin_done;
		s_twin = NULL;
		if (mean < 0) {
			f.mean = -1;
		}
	}
	if (send) {
		isp_out_send(&f);
	} else {
		OSSafeReleaseNULL(f.s2d);
		OSSafeReleaseNULL(f.si);
		OSSafeReleaseNULL(f.sm);
	}
}

/* lavender (mk_ispwait.py): lv_isp_wait = how long (ms) the first frame waits for the sensor's first one */''')

sub(isp, '''isp_frame_tick(thread_call_param_t, thread_call_param_t)
{
	if (!s_isp_run) {
		return;
	}''', '''isp_frame_tick(thread_call_param_t, thread_call_param_t)
{
	if (!s_isp_run) {
		isp_gpu_frame_finish(false);    /* lavender (mk_ispgpu.py) */
		return;
	}''')

sub(isp, '''	struct isp_buf bi, bm;
	/* (mk_ispstill.py) a still asked for (pools 2 + 3) goes first;''', '''	/* lavender (mk_ispgpu.py) the frame the GPU helper had since the last tick goes out first (before any look
	 * at the raw frames: the one it reads stays held until then) */
	isp_gpu_frame_finish(true);
	struct isp_buf bi, bm;
	/* (mk_ispstill.py) a still asked for (pools 2 + 3) goes first;''')

sub(isp, '''	if (selector == 13 && args->structureOutput != NULL && args->structureOutputSize >= 16) {''',
    '''	if (selector == 90) {                   /* lavender (mk_ispgpu.py) */
		return isp_gpu_wait(args);
	}
	if (selector == 91) {
		return isp_gpu_answer(args);
	}
	if (selector == 13 && args->structureOutput != NULL && args->structureOutputSize >= 16) {''')

# camera start: the GPU path again (a stop after misses), the boot-args
sub(isp, '''		s_isp_run = 1;
		s_isp_sess_sends = 0;                   /* (mk_ispsesslog.py) */''', '''		s_isp_run = 1;
		s_isp_sess_sends = 0;                   /* (mk_ispsesslog.py) */
		/* lavender (mk_ispgpu.py) */
		s_gpu_on = 0;
		(void)PE_parse_boot_argn("lv_isp_gpu", &s_gpu_on, sizeof(s_gpu_on));
		(void)PE_parse_boot_argn("lv_isp_gpu_wait_ms", &s_gpu_wait_ms, sizeof(s_gpu_wait_ms));
		s_gpu_miss = 0;
		s_gpu_sess_n = 0;
		isp_gpu_lock_make();''')

for p in S:
    open(f'{tree}/{p}', 'w', newline='').write(S[p])
print('ok')
