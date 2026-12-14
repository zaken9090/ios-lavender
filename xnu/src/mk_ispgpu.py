r"""lavender: the camera frames' conversion on the GPU (patch 1454), kernel side.

The raw-to-4:2:0 conversion on the CPU costs ~48 ms of CPU a 1080p frame: at the sensor's 120 frames/s it takes
every core (runs hf1214a-f). Now, with boot-arg lv_isp_gpu=1, a helper thread in mediaserverd (LVMetal, built
into the userland: LVIspGPU.m) converts each frame on the Adreno:
  - the raw buffers are GPU-pool memory with rows of a multiple of 64 bytes (the GPU's pitch) and each is
    published once as an 8-bit surface the GPU imports (sweet_surface_create_pool_view);
  - the frame tick still runs the CPU bands, but only for the statistics (every 4th row, no output: AE, AWB, AF
    as before) and then posts a job: the raw surface, the crop, the colour tables of this frame and the output
    surfaces with their planes; the helper takes it with selector 90 (blocks up to a second) and answers with
    selector 91;
  - an answer within lv_isp_gpu_wait_ms (default 40) completes the frame (the CPU's cache lines of the outputs
    are dropped, the surfaces get a new seed); no answer: the CPU converts the frame as before, and after three
    misses in a row the GPU path stops until the next camera start.
Without the boot-arg, or without the helper, nothing changes.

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
sub(cam, '''		cr_stride = (cr_w * 10 / 8 + 7) & ~7u;          /* RAW10, 8-byte lines */''',
    '''		cr_stride = (cr_w * 10 / 8 + 7) & ~7u;          /* RAW10, 8-byte lines */
		/* lavender (mk_ispgpu.py): lines of a multiple of 64 bytes (the GPU's pitch) when the buffer has room */
		if ((uint64_t)((cr_w * 10 / 8 + 63) & ~63u) * cr_h <= (4u << 20)) {      /* (RDI_BUF) */
			cr_stride = (cr_w * 10 / 8 + 63) & ~63u;
		}''')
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
	uint32_t raw_sid, raw_w, raw_h, raw_bpr;        /* the raw buffer's surface: raw_bpr bytes a line, 8-bit */
	uint32_t rx0, rwu, ry0, rhu, front, full, W, H, nout, pad;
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
 * row), then the job goes out and the answer is waited for. False: the caller converts on the CPU.
 */
static bool
isp_gpu_plane_ok(SweetSurface *s)
{
	return s != NULL && s->planeCount >= 2 && (s->pixelFormat == 0x34323076 || s->pixelFormat == 0x34323066) &&
	       (s->planes[0].bytesPerRow & 63) == 0 && (s->planes[1].bytesPerRow & 63) == 0 && s->planes[0].width <= 4096 &&
	       s->gpuPool;
}

static bool
isp_gpu_convert(SweetSurface *si, SweetSurface *s2, int *mean_out)
{
	uint64_t now = mach_absolute_time(), ns = 0;
	if (!s_gpu_on || s_gpu_lock == NULL || s_gpu_alive == 0) {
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
	/* the raw buffer's surface, made once */
	SweetSurface *rs = NULL;
	for (unsigned i = 0; i < 8 && rs == NULL; i++) {
		if (s_gpu_raw[i].pa == rpa && s_gpu_raw[i].s != NULL && s_gpu_raw[i].s->bytesPerRow == s_job.rs &&
		    s_gpu_raw[i].s->height == s_job.rh) {
			rs = s_gpu_raw[i].s;
		} else if (s_gpu_raw[i].pa == 0) {
			rs = sweet_surface_create_pool_view(rpa, s_job.rs, s_job.rh, s_job.rs, 1, 0x4c303038);       /* L008 */
			if (rs == NULL) {
				return false;
			}
			s_gpu_raw[i].pa = rpa;
			s_gpu_raw[i].s = rs;
			LOG("gpu: raw buffer %#llx as surface %u (%ux%u)", rpa, rs->id, s_job.rs, s_job.rh);
		}
	}
	if (rs == NULL || (s_job.rs & 63) != 0) {
		return false;
	}
	struct lv_isp_gpujob *j = &s_gpu_job;
	IOLockLock(s_gpu_lock);
	bzero(j, sizeof(*j));
	j->magic = LV_ISP_GPUJOB_MAGIC;
	j->seq = ++s_gpu_seq;
	j->raw_sid = rs->id;
	j->raw_w = s_job.rs;
	j->raw_h = s_job.rh;
	j->raw_bpr = s_job.rs;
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
	SweetSurface *o[2] = { si, two ? s2 : NULL };
	for (unsigned i = 0; i < j->nout; i++) {
		j->out[i].sid = o[i]->id;
		j->out[i].yoff = o[i]->planes[0].offset;
		j->out[i].ybpr = o[i]->planes[0].bytesPerRow;
		j->out[i].coff = o[i]->planes[1].offset;
		j->out[i].cbpr = o[i]->planes[1].bytesPerRow;
		j->out[i].pa = o[i]->scanoutPhys;
	}
	memcpy(j->lut, s_lut, sizeof(j->lut));
	const uint32_t seq = j->seq;
	s_gpu_posted++;
	IOLockWakeup(s_gpu_lock, (void *)&s_gpu_posted, false);
	uint64_t deadline = 0;
	clock_interval_to_deadline(s_gpu_wait_ms, kMillisecondScale, &deadline);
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
	absolutetime_to_nanoseconds(mach_absolute_time() - now, &us);
	s_gpu_us += us / 1000;
	if (!ok) {
		s_gpu_fb++;
		if (++s_gpu_miss >= 3) {
			s_gpu_on = 0;
			LOG("gpu: no answer for frame %u (result %#x) three times in a row: the CPU converts until the next camera start",
			    seq, s_gpu_result);
		}
		return false;
	}
	s_gpu_miss = 0;
	/* what the CPU's cache may hold of the outputs is stale now (the lines are clean: drop them) */
	for (unsigned i = 0; i < j->nout; i++) {
		uint8_t *va = (uint8_t *)o[i]->kernelAddress();
		if (va != NULL) {
			const struct sweet_surface_plane *yp = &o[i]->planes[0], *cp = &o[i]->planes[1];
			sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height -
			    yp->offset));
		}
		sweet_surface_touch(o[i]);
	}
	if (two) {
		s_twin_done = true;
	}
	if (++s_gpu_n % 300 == 1) {
		LOG("gpu: frame %u converted by the helper (%u so far, %u by the CPU instead), %llu us a frame with the statistics",
		    seq, s_gpu_n, s_gpu_fb, s_gpu_us / s_gpu_n);
	}
	*mean_out = mean;
	return true;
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

sub(isp, '''			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
			s_twin = NULL;''', '''			int mean = -1;
			/* lavender (mk_ispgpu.py): the GPU helper converts the frame when it is there */
			if (!(s_isp_frames == 2 && isp_gpu_convert(si, s_twin, &mean))) {
				mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
			}
			s_twin = NULL;''')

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
		isp_gpu_lock_make();''')

for p in S:
    open(f'{tree}/{p}', 'w', newline='').write(S[p])
print('ok')
