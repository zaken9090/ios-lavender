r"""lavender: a smooth camera preview - four raw buffers, the conversion on four cores, AE on the sensor first (patch 1422).

User report: the preview lagged and "floated" when the phone moved. Three causes:
- one raw buffer: the VFE wrote frame N+1 into the buffer the ISP was still converting, so a moving picture came
  out torn (top of one frame, bottom of the next);
- the conversion took 50 ms a frame on one core: about 18 preview frames a second;
- two AE loops fought: the ISP's digital gain (fast) reached the target first and left the sensor at analog gain
  1.6x with a whole-frame exposure and x7 digital gain - long exposures (motion blur) and amplified noise.

Fix:
- bsd/dev/sweet_cam.c: up to four raw buffers (lv_cam_bufs, default 4: the pool one plus physically contiguous
  ones below 3 GB, where the Venus bank maps one to one). At each start of frame the write master gets a buffer
  that is neither the one being written, the newest whole frame nor the one the ISP holds; at each frame done
  that buffer becomes the newest. The ISP takes the newest and holds it (a lock-free handshake: it publishes the
  index and checks it is still the newest). A marker in each buffer's last bytes counts frames that were not
  written whole ("torn" in the 5-s status line).
- iokit/Kernel/arm/LavenderIsp.cpp: the conversion in horizontal bands on lv_cam_bands threads (default 4: this
  one plus three band threads), each with its own line copies; a cacheable view per raw buffer.
- AE: the sensor's exposure and gain are set from the linear level of the raw green (lv_cam_aetarget, default
  800 = 50/255 x16 at unity gain); exposure first up to 20 ms (in steps of 10 ms above that, the mains flicker
  period), then gain up to 8x, then exposure up to 30 ms, then gain up to the sensor's maximum. The ISP's digital
  gain only makes up what the sensor cannot reach.

usage: python mk_camfast2.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, s.count(old), old[:70])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


def replace_between(rel, start, end, new):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    a = s.index(start)
    b = s.index(end, a)
    s = s[:a] + new + s[b:]
    open(path, 'w', newline='').write(s)


# ---------------------------------------------------------------- sweet_cam.c
patch('bsd/dev/sweet_cam.c', [
('''void lv_cam_live_ae(uint32_t mean);
''', '''uint32_t lv_cam_live_ae(uint32_t lin16);
'''),
('''#include <kern/kalloc.h>
''', '''#include <kern/kalloc.h>
#include <vm/pmap.h>                    /* lavender (mk_camfast2.py) */
#include <vm/vm_kern.h>
extern ppnum_t pmap_find_phys(pmap_t pmap, addr64_t va);
'''),
('''static vm_offset_t cr_phy, cr_csid, cr_ispif, cr_mux, cr_vfe, cr_vbif, cr_smmu, cr_buf;
static uint64_t cr_buf_pa;
''', '''static vm_offset_t cr_phy, cr_csid, cr_ispif, cr_mux, cr_vfe, cr_vbif, cr_smmu, cr_buf;
static uint64_t cr_buf_pa;

/*
 * lavender (mk_camfast2.py): the live stream's raw buffers - the pool one (cr_buf) plus contiguous ones below 3 GB.
 * cr_latest: the newest whole frame's buffer; cr_hold: the one the ISP reads (both ~0: none).
 */
#define RDI_NB          4
#define RDI_MARK        0xa5a5a5a5a5a5a5a5ull
void sweet_dcache_flush(vm_offset_t addr, unsigned length);
static vm_offset_t cr_bufs[RDI_NB];
static uint64_t cr_bufs_pa[RDI_NB];
static unsigned cr_nb = 1;
static volatile uint32_t cr_latest = ~0u, cr_hold = ~0u;
'''),
('''	memset((void *)cr_buf, 0xa5, RDI_BUF);
	if (!cam_smmu()) {''', '''	memset((void *)cr_buf, 0xa5, RDI_BUF);
	/* lavender (mk_camfast2.py): the other raw buffers, once (contiguous, below 3 GB: the Venus bank's 1:1 part) */
	{
		static bool tried;
		unsigned want = RDI_NB;
		(void)PE_parse_boot_argn("lv_cam_bufs", &want, sizeof(want));
		cr_bufs[0] = cr_buf;
		cr_bufs_pa[0] = cr_buf_pa;
		for (unsigned i = cr_nb; !tried && i < want && i < RDI_NB; i++) {
			vm_offset_t va = 0;
			if (kmem_alloc_contig(kernel_map, &va, RDI_BUF, PAGE_MASK, (ppnum_t)atop(0xC0000000ull) - 1, 0,
			    KMA_DATA | KMA_ZERO | KMA_PERMANENT, VM_KERN_MEMORY_IOKIT) != KERN_SUCCESS) {
				printf("LV CAM: rdi: no contiguous memory for raw buffer %u\\n", i);
				break;
			}
			ppnum_t pn = pmap_find_phys(kernel_pmap, (addr64_t)va);
			if (pn == 0 || ptoa_64(pn) + RDI_BUF > 0xC0000000ull) {
				printf("LV CAM: rdi: raw buffer %u at 0x%llx: not usable\\n", i, pn ? ptoa_64(pn) : 0);
				break;
			}
			sweet_dcache_flush(va, RDI_BUF);        /* (no dirty line over what the VFE writes) */
			cr_bufs[i] = va;
			cr_bufs_pa[i] = ptoa_64(pn);
			cr_nb = i + 1;
		}
		if (!tried) {
			printf("LV CAM: rdi: %u raw buffers\\n", cr_nb);
		}
		tried = true;
	}
	if (!cam_smmu()) {'''),
('''static void
cam_live_run(void)
{''', '''/* lavender (mk_camfast2.py): a marker in the frame's last bytes; still there at frame done: not written whole */
static void
cam_buf_mark(unsigned i)
{
	vm_offset_t p = cr_bufs[i] + (vm_offset_t)RDI_STRIDE * RDI_H - 8;
	*(volatile uint64_t *)p = RDI_MARK;
	sweet_dcache_flush(p & ~(vm_offset_t)63, 64);
}

static bool
cam_buf_marked(unsigned i)
{
	vm_offset_t p = cr_bufs[i] + (vm_offset_t)RDI_STRIDE * RDI_H - 8;
	sweet_dcache_flush(p & ~(vm_offset_t)63, 64);
	return *(volatile uint64_t *)p == RDI_MARK;
}

/* the buffer for the next frame: not the one written now, not the newest whole frame, not the ISP's */
static unsigned
cam_buf_next(unsigned cur)
{
	OSMemoryBarrier();
	uint32_t latest = cr_latest, hold = cr_hold;
	for (unsigned i = 1; i <= cr_nb; i++) {
		unsigned c = (cur + i) % cr_nb;
		if (c != cur && c != latest && c != hold) {
			return c;
		}
	}
	for (unsigned i = 1; i <= cr_nb; i++) {
		unsigned c = (cur + i) % cr_nb;
		if (c != cur && c != hold) {
			return c;
		}
	}
	return cur;
}

static void
cam_live_run(void)
{'''),
('''	wr(cr_vfe, 0x0c4, 0xffffffffu);         /* every frame of the 32 (lv:camraw wrote one: 1 frame/s) */
	wr(cr_vfe, 0x4ac, 2);
	bad += cam_write_table(&cam_start, "start");''', '''	wr(cr_vfe, 0x0c4, 0xffffffffu);         /* every frame of the 32 (lv:camraw wrote one: 1 frame/s) */
	wr(cr_vfe, 0x4ac, 2);
	/* (mk_camfast2.py) cam_rdi_on gave the write master buffer 0 */
	unsigned bprog = 0, bcur = 0;
	uint32_t torn = 0;
	cr_latest = ~0u;
	cr_hold = ~0u;
	cam_buf_mark(0);
	bad += cam_write_table(&cam_start, "start");'''),
('''		if (s0 & (1u << 8)) {
			done++;
			cam_live_seq++;
		}
		if (s1 & (1u << 29)) {          /* start of frame: the write master again for the next one */
			sof++;
			wr(cr_vfe, 0x0a4, (uint32_t)cr_buf_pa);
			wr(cr_vfe, 0x0ac, (uint32_t)cr_buf_pa);
			wr(cr_vfe, 0x4ac, 2);
		}''', '''		if (s0 & (1u << 8)) {
			done++;
			if (cr_nb > 1 && cam_buf_marked(bcur)) {
				torn++;                 /* (mk_camfast2.py) the frame did not reach its last bytes */
			} else {
				cr_latest = bcur;
				OSMemoryBarrier();
				cam_live_seq++;
			}
		}
		if (s1 & (1u << 29)) {          /* start of frame: this frame writes the buffer given before; the next one's */
			sof++;
			bcur = bprog;
			bprog = cam_buf_next(bcur);
			if (cr_nb > 1) {
				cam_buf_mark(bprog);
			}
			wr(cr_vfe, 0x0a4, (uint32_t)cr_bufs_pa[bprog]);
			wr(cr_vfe, 0x0ac, (uint32_t)cr_bufs_pa[bprog]);
			wr(cr_vfe, 0x4ac, 2);
		}'''),
('''			printf("LV CAM: live: %u s: start of frame %u, frames written %u, overflow %u; exposure %u gain 0x%x (%u writes, "
			    "errors 0x%x; the sensor has 0x%x 0x%x)\\n", said, sof, done, ovf, exp, gain, nset, werr, re, rg);''',
 '''			printf("LV CAM: live: %u s: start of frame %u, frames written %u (torn %u, %u buffers), overflow %u; exposure %u "
			    "gain 0x%x (%u writes, errors 0x%x; the sensor has 0x%x 0x%x)\\n", said, sof, done, torn, cr_nb, ovf, exp, gain,
			    nset, werr, re, rg);'''),
('''		if (cam_live_up && cr_buf_pa != 0) {    /* (mk_camlive.py) the live frame, as it is in the buffer now */
			printf("LV CAM: live: the frame buffer now (frame %u)\\n", cam_live_seq);
			lv_usb_shot_raw(cr_buf_pa, RDI_W, RDI_H, RDI_STRIDE);''',
 '''		if (cam_live_up && cr_buf_pa != 0) {    /* (mk_camlive.py) the live frame, as it is in the buffer now */
			uint32_t l = cr_latest;         /* (mk_camfast2.py) the newest whole one */
			printf("LV CAM: live: the frame buffer now (frame %u)\\n", cam_live_seq);
			lv_usb_shot_raw(l < cr_nb ? cr_bufs_pa[l] : cr_buf_pa, RDI_W, RDI_H, RDI_STRIDE);'''),
('''	return cam_live_up && cr_buf != 0 ? cr_buf_pa : 0;''',
 '''	uint32_t h = cr_hold;                   /* (mk_camfast2.py) the buffer lv_cam_live_frame gave out */
	return cam_live_up && cr_buf != 0 && h < cr_nb ? cr_bufs_pa[h] : 0;'''),
('''	if (!cam_live_up || cam_live_seq == 0 || cr_buf == 0) {
		return -1;
	}
	*raw = (const uint8_t *)cr_buf;''', '''	if (!cam_live_up || cam_live_seq == 0 || cr_buf == 0) {
		return -1;
	}
	/* (mk_camfast2.py) hold the newest whole frame: publish its index, then check it is still the newest (the
	 * camera thread picks the next buffer after it has made another one the newest, and never the held one) */
	uint32_t l;
	do {
		l = cr_latest;
		cr_hold = l;
		OSMemoryBarrier();
	} while (l != cr_latest);
	if (l >= cr_nb) {
		return -1;
	}
	*raw = (const uint8_t *)cr_bufs[l];'''),
])

replace_between('bsd/dev/sweet_cam.c',
    '/* a simple AE: exposure first (up to lv_cam_maxexp lines), then gain; luma target 110 of 255 */',
    '/* lavender (mk_ispmeta.py): the exposure (lines), analog gain (0x20 = 1x) and frame length (lines) in force, for',
'''/*
 * lavender (mk_camfast2.py): AE on the sensor first. lin16: the raw green's mean above black, 8-bit scale x16, at the
 * ISP's unity gain. Exposure up to 20 ms (whole 10 ms steps above 10 ms: the mains flicker), gain up to 8x, exposure
 * up to 30 ms, gain up to the maximum. Returns the digital gain (1/256) the ISP adds for what the sensor cannot reach.
 */
uint32_t lv_cam_live_ae(uint32_t lin16);
uint32_t
lv_cam_live_ae(uint32_t lin16)
{
	uint32_t vts = cam_live_vts, maxexp = vts - 16, target = 800;
	(void)PE_parse_boot_argn("lv_cam_maxexp", &maxexp, sizeof(maxexp));
	(void)PE_parse_boot_argn("lv_cam_aetarget", &target, sizeof(target));
	uint32_t p10 = vts * 3 / 10;            /* lines in 10 ms at 30 frames/s */
	if (p10 == 0) {
		p10 = 1;
	}
	const uint32_t gmax = cam_front ? 0x1f0 : 0x200, gmid = 0x100;    /* OV13855 15.5x, S5KGM1 16x; 8x */
	const uint32_t e1 = MIN(2 * p10, maxexp), e2 = MIN(3 * p10, maxexp);
	uint64_t total = (uint64_t)cam_live_want_exp * cam_live_want_gain;     /* exposure x gain (gain 0x20 = 1x) */
	uint64_t want = total * target / (lin16 ? lin16 : 1);
	const uint64_t lo = 4ull * 0x20, top = (uint64_t)e2 * gmax;
	uint32_t dg = want > top ? (uint32_t)MIN(want * 256 / top, 65536ull) : 256;
	if (want * 100 > total * 88 && want * 100 < total * 112) {
		return dg;                      /* inside the dead band */
	}
	want = (total + want) / 2;              /* half the way per step */
	want = want < lo ? lo : want > top ? top : want;
	uint32_t lines;
	if (want <= (uint64_t)e1 * 0x20) {
		lines = (uint32_t)(want / 0x20);
		if (lines >= p10) {
			lines = lines / p10 * p10;
		}
		lines = lines < 4 ? 4 : lines;
	} else if (want <= (uint64_t)e1 * gmid) {
		lines = e1;
	} else if (want <= (uint64_t)e2 * gmid) {
		lines = (uint32_t)(want / gmid) / p10 * p10;
		lines = lines < e1 ? e1 : lines;
	} else {
		lines = e2;
	}
	uint64_t gain = want / lines;
	cam_live_want_exp = lines;
	cam_live_want_gain = (uint32_t)(gain < 0x20 ? 0x20 : gain > gmax ? gmax : gain);
	return dg;
}

''')

# ---------------------------------------------------------------- LavenderIsp.cpp
patch('iokit/Kernel/arm/LavenderIsp.cpp', [
('''extern "C" void lv_cam_live_ae(uint32_t mean);
''', '''extern "C" uint32_t lv_cam_live_ae(uint32_t lin16);           /* (mk_camfast2.py) */
'''),
('''static uint32_t s_cam_seq_lines = ~0u;
static uint32_t s_cam_dg = 1024;        /* digital gain, 1/256 (x4 to start); the ISP's part of the AE */''',
 '''static uint32_t s_cam_dg = 256;         /* digital gain, 1/256; the ISP's part of the AE (mk_camfast2.py: what the sensor
                                         * cannot reach) */
static uint32_t s_cam_lin16;            /* (mk_camfast2.py) the raw green's mean above black, 8-bit x16 */'''),
('''				lv_cam_live_ae((uint32_t)mean);
				/* digital gain: an eighth of the way to luma 110 per step, x1..x64 */
				if (mean < 95 || mean > 125) {
					uint64_t want = (uint64_t)s_cam_dg * 110 / (uint32_t)(mean ? mean : 1);
					want = (s_cam_dg * 7ull + want) / 8;
					s_cam_dg = (uint32_t)(want < 256 ? 256 : want > 16384 ? 16384 : want);
				}''', '''				/* (mk_camfast2.py) the sensor's exposure and gain from the linear level; a quarter of the way
				 * to the digital gain it leaves, x1..x64 */
				uint64_t want = lv_cam_live_ae(s_cam_lin16);
				want = (s_cam_dg * 3ull + want) / 4;
				s_cam_dg = (uint32_t)(want < 256 ? 256 : want > 16384 ? 16384 : want);'''),
('''	s_isp_lock = IOLockAlloc();
	s_isp_tc = thread_call_allocate_with_options(isp_frame_tick, NULL, THREAD_CALL_PRIORITY_HIGH, 0);''',
 '''	s_isp_lock = IOLockAlloc();
	s_isp_tc = thread_call_allocate_with_options(isp_frame_tick, NULL, THREAD_CALL_PRIORITY_HIGH, 0);
	isp_bands_start();                      /* (mk_camfast2.py) */'''),
])

replace_between('iokit/Kernel/arm/LavenderIsp.cpp', 'static int\nisp_fill_camera(SweetSurface *s)\n{',
    '/* (mk_ispstill.py) one image of pool pi and one metadata buffer of pool pm out of the queue */', r'''/*
 * lavender (mk_camfast2.py): the conversion in horizontal bands, band 0 on the frame tick's thread and the others on
 * band threads (lv_cam_bands, default 4); each band copies its own raw lines and builds its own rows.
 */
#define ISP_NBAND 4
static struct {
	const uint8_t *raw;
	uint8_t *va;
	const struct sweet_surface_plane *yp, *cp;
	uint32_t rw, rh, rs, W, H, front, full, bands;
} s_job;
static struct {
	uint64_t ysum, asum, asumY, an, gsum, gn;
} s_band_out[ISP_NBAND];
static uint32_t s_cam_bands = ISP_NBAND, s_band_threads;
static volatile uint32_t s_job_gen;
static volatile SInt32 s_job_done;
static IOLock *s_band_lock;
static uint8_t s_lut[3][1024];
static uint32_t s_colb[4096];

static void
isp_band(unsigned k)
{
	static uint8_t lines[ISP_NBAND][2][8192], yrow[ISP_NBAND][4096], crow[ISP_NBAND][4096];
	const uint32_t W = s_job.W, H = s_job.H, rs = s_job.rs, rh = s_job.rh;
	const bool front = s_job.front != 0, full = s_job.full != 0;
	uint32_t y0 = (H * k / s_job.bands) & ~1u, y1 = k + 1 == s_job.bands ? H : (H * (k + 1) / s_job.bands) & ~1u;
	const uint8_t *lr = s_lut[0], *lg = s_lut[1], *lb = s_lut[2];
	const uint32_t n = rs < sizeof(lines[0][0]) ? rs : (uint32_t)sizeof(lines[0][0]);
	uint64_t ysum = 0, asum = 0, asumY = 0, an = 0, gsum = 0;
	uint32_t have = ~0u;
	for (uint32_t y = y0; y < y1; y++) {
		uint32_t ry = ((uint64_t)y * rh / H) & ~1u;
		/* the two raw lines into this band's memory first */
		if (have != ry) {
			memcpy(lines[k][0], s_job.raw + (uint64_t)ry * rs, n);
			memcpy(lines[k][1], s_job.raw + (uint64_t)(ry + 1) * rs, n);
			have = ry;
		}
		const uint8_t *r0 = lines[k][0], *r1 = lines[k][1];
		uint8_t *yout = s_job.va + s_job.yp->offset + (uint64_t)y * s_job.yp->bytesPerRow;
		uint8_t *cout = (y & 1) ? NULL : s_job.va + s_job.cp->offset + (uint64_t)(y / 2) * s_job.cp->bytesPerRow;
		uint8_t *yo = yrow[k], *co = cout != NULL ? crow[k] : NULL;
		for (uint32_t x = 0; x < W; x++) {
			uint32_t b = s_colb[x];
			uint32_t kk = b >> 24, l = (b & 0xffffff) - kk + 4;    /* kk: the pixel in its group of 4; l: the low bits' byte */
			b &= 0xffffff;
			int p00 = r0[b] << 2 | ((r0[l] >> (2 * kk)) & 3), p01 = r0[b + 1] << 2 | ((r0[l] >> (2 * kk + 2)) & 3);
			int p10 = r1[b] << 2 | ((r1[l] >> (2 * kk)) & 3), p11 = r1[b + 1] << 2 | ((r1[l] >> (2 * kk + 2)) & 3);
			int R, G, B;
			if (front) {
				B = p00; G = (p01 + p10) >> 1; R = p11;
			} else {
				G = (p00 + p11) >> 1; R = p01; B = p10;
			}
			gsum += (uint32_t)(G > 64 ? G - 64 : 0);
			R = lr[R];                                 /* 10 bits, black 64, digital gain x white balance, gamma */
			G = lg[G];
			B = lb[B];
			int Y = (77 * R + 150 * G + 29 * B) >> 8;
			ysum += (uint32_t)Y;
			yo[x] = (uint8_t)(full ? Y : 16 + ((Y * 219) >> 8));
			if (co != NULL && !(x & 1)) {
				int cb = 128 + ((-43 * R - 85 * G + 128 * B) >> 8), cr = 128 + ((128 * R - 107 * G - 21 * B) >> 8);
				if (!full) {
					cb = 128 + (((cb - 128) * 224) >> 8);
					cr = 128 + (((cr - 128) * 224) >> 8);
				}
				co[x] = (uint8_t)(cb < 0 ? 0 : cb > 255 ? 255 : cb);
				co[x + 1] = (uint8_t)(cr < 0 ? 0 : cr > 255 ? 255 : cr);
			}
		}
		memcpy(yout, yo, W);
		if (cout != NULL) {
			memcpy(cout, co, W);
		}
		if (y >= H / 3 && y < 2 * H / 3 && (y & 1) == 0) {      /* (mk_af.py) sharpness of the middle third */
			for (uint32_t x = W / 3; x < 2 * W / 3; x++) {
				int d = (int)yo[x] - (int)yo[x - 2];
				asum += (uint32_t)(d < 0 ? -d : d);
				asumY += yo[x];
			}
			an += W / 3;
		}
	}
	s_band_out[k].ysum = ysum;
	s_band_out[k].asum = asum;
	s_band_out[k].asumY = asumY;
	s_band_out[k].an = an;
	s_band_out[k].gsum = gsum;
	s_band_out[k].gn = (uint64_t)(y1 - y0) * W;
}

static void
isp_band_worker(void *arg, wait_result_t)
{
	const unsigned k = (unsigned)(uintptr_t)arg;
	uint32_t seen = 0;
	IOLockLock(s_band_lock);
	seen = s_job_gen;
	for (;;) {
		while (s_job_gen == seen) {
			IOLockSleep(s_band_lock, (void *)&s_job_gen, THREAD_UNINT);
		}
		seen = s_job_gen;
		IOLockUnlock(s_band_lock);
		OSMemoryBarrier();
		if (k < s_job.bands) {
			isp_band(k);
		}
		OSMemoryBarrier();
		OSIncrementAtomic(&s_job_done);
		IOLockLock(s_band_lock);
	}
}

static void
isp_bands_start(void)
{
	PE_parse_boot_argn("lv_cam_bands", &s_cam_bands, sizeof(s_cam_bands));
	s_cam_bands = s_cam_bands < 1 ? 1 : s_cam_bands > ISP_NBAND ? ISP_NBAND : s_cam_bands;
	s_band_lock = IOLockAlloc();
	for (unsigned k = 1; s_band_lock != NULL && k < s_cam_bands; k++) {
		thread_t t;
		if (kernel_thread_start((thread_continue_t)isp_band_worker, (void *)(uintptr_t)k, &t) != KERN_SUCCESS) {
			break;
		}
		thread_deallocate(t);
		s_band_threads++;
	}
}

static int
isp_fill_camera(SweetSurface *s)
{
	const uint8_t *raw;
	uint32_t rw, rh, rs, seq, front;
	uint8_t *va = (uint8_t *)s->kernelAddress();
	if (va == NULL || s->planeCount < 2 || lv_cam_live_frame(&raw, &rw, &rh, &rs, &seq, &front) != 0) {
		return -1;
	}
	uint64_t t0 = mach_absolute_time();
	/*
	 * lavender (mk_ispfast.py): the RDI buffer is Normal non-cacheable: the line copies took ~23 ms a frame. A cacheable
	 * view of it (a descriptor of its own, mapped once), invalidated before each frame, reads at cache speed.
	 * (mk_camfast2.py) one view per raw buffer.
	 */
	static struct {
		uint64_t pa;
		const uint8_t *va;
	} cv[4];
	uint64_t rpa = lv_cam_live_pa();
	const uint8_t *cview = NULL;
	for (unsigned i = 0; rpa != 0 && cview == NULL && i < 4; i++) {
		if (cv[i].pa == rpa) {
			cview = cv[i].va;
		} else if (cv[i].pa == 0) {
			IOMemoryDescriptor *md = IOMemoryDescriptor::withAddressRange(rpa, 4u << 20,
			    kIODirectionInOut | (kIOCopybackCache << kIOMemoryBufferCacheShift), TASK_NULL);
			IOMemoryMap *map = md != NULL ? md->map(kIOMapCopybackCache) : NULL;
			if (map != NULL) {
				cv[i].va = (const uint8_t *)map->getVirtualAddress();      /* (kept for good, with md) */
				cv[i].pa = rpa;
				cview = cv[i].va;
				LOG("the raw buffer %#llx: a cacheable view for the conversion", rpa);
			} else {
				OSSafeReleaseNULL(md);
			}
			break;
		}
	}
	if (cview != NULL && (uint64_t)rs * rh <= (4u << 20)) {
		sweet_dcache_flush((vm_offset_t)cview, (unsigned)((uint64_t)rs * rh));
		raw = cview;
	}
	if (s_cam_gamma[255] == 0) {
		for (uint32_t i = 0; i < 256; i++) {      /* about x^(1/2.2): a square-root curve with a linear foot */
			uint32_t v = i < 4 ? i * 4 : 0;
			if (i >= 4) {
				uint32_t r = 0;
				while ((r + 1) * (r + 1) <= i * 255) {
					r++;
				}
				v = r;
			}
			s_cam_gamma[i] = (uint8_t)(v > 255 ? 255 : v);
		}
	}
	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	uint32_t W = yp->width & ~1u, H = yp->height & ~1u;
	bool full = s->pixelFormat == 0x34323066;       /* 420f */
	static uint32_t colw;
	if (W > 4096) {
		W = 4096;
	}
	if (colw != W || s_colb[W - 1] == 0) {
		for (uint32_t x = 0; x < W; x++) {
			uint32_t rx = ((uint64_t)x * rw / W) & ~1u;
			s_colb[x] = ((rx >> 2) * 5 + (rx & 3)) | (rx & 3) << 24;  /* rx even: rx + 1 is the next byte (same group) */
		}
		colw = W;
	}
	/* Bayer: main GRBG (G R / B G), front BGGR (B G / G R) */
	s_af_front = front;
	int64_t gg = (int64_t)s_cam_dg << 8, gr = (int64_t)s_cam_dg * s_cam_wb_r, gb = (int64_t)s_cam_dg * s_cam_wb_b;
	/* lavender (mk_ispfast.py): black level, gain and gamma of a 10-bit value per colour, one table each */
	static int64_t lutFor[3] = { -1, -1, -1 };
	const int64_t gains[3] = { gr, gg, gb };
	for (uint32_t c = 0; c < 3; c++) {
		if (lutFor[c] != gains[c]) {
			for (int v = 0; v < 1024; v++) {
				int o = (int)(((v - 64) * gains[c]) >> 18);
				s_lut[c][v] = s_cam_gamma[o < 0 ? 0 : o > 255 ? 255 : o];
			}
			lutFor[c] = gains[c];
		}
	}
	/* (mk_camfast2.py) the bands */
	s_job.raw = raw;
	s_job.va = va;
	s_job.yp = yp;
	s_job.cp = cp;
	s_job.rw = rw;
	s_job.rh = rh;
	s_job.rs = rs;
	s_job.W = W;
	s_job.H = H;
	s_job.front = front;
	s_job.full = full;
	s_job.bands = s_band_threads + 1 < s_cam_bands ? s_band_threads + 1 : s_cam_bands;
	uint32_t workers = s_band_threads;
	if (workers != 0) {
		s_job_done = 0;
		OSMemoryBarrier();
		IOLockLock(s_band_lock);
		s_job_gen++;
		IOLockWakeup(s_band_lock, (void *)&s_job_gen, false);
		IOLockUnlock(s_band_lock);
	}
	isp_band(0);
	for (uint32_t i = 0; workers != 0 && (uint32_t)s_job_done < workers; i++) {
		if (i > 40000) {                /* 200 ms: the band threads are stuck; this thread alone from now on */
			LOG("camera: the band threads did not finish (%d of %u): one band from now on", (int)s_job_done, workers);
			s_band_threads = 0;
			break;
		}
		delay(5);
	}
	OSMemoryBarrier();
	uint64_t ysum = 0, asum = 0, asumY = 0, an = 0, gsum = 0, gn = 0;
	for (uint32_t k = 0; k < s_job.bands; k++) {
		ysum += s_band_out[k].ysum;
		asum += s_band_out[k].asum;
		asumY += s_band_out[k].asumY;
		an += s_band_out[k].an;
		gsum += s_band_out[k].gsum;
		gn += s_band_out[k].gn;
	}
	if (an != 0 && asumY != 0) {
		s_af_sharp = (uint32_t)(asum * 128 * 1024 / asumY);    /* (mk_af.py) per sample, at mean luma 128, x1024 */
	}
	if (gn != 0) {
		s_cam_lin16 = (uint32_t)(gsum * 4 / gn);        /* 10-bit above black / 4 = 8-bit, x16 */
	}
	sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	sweet_surface_touch(s);
	static uint32_t n;
	if (n++ % 60 == 0) {
		uint64_t ns = 0;
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		const uint8_t *mid = raw + (uint64_t)(rh / 2) * rs + rs / 2;
		const uint8_t *ym = va + yp->offset + (uint64_t)(H / 2) * yp->bytesPerRow + W / 2;
		const uint8_t *cm = va + cp->offset + (uint64_t)(H / 4) * cp->bytesPerRow + (W / 2 & ~1u);
		LOG("camera frame %u: raw %u (%ux%u) -> %ux%u %s in %llu ms (%u bands), luma %llu, linear %u/16; raw mid %02x %02x %02x "
		    "%02x %02x, digital gain %u/256, out mid Y %u Cb %u Cr %u (planes %ux%u bpr %u, %ux%u bpr %u)", n, seq, rw, rh, W, H,
		    full ? "420f" : "420v", ns / 1000000, s_job.bands, ysum / ((uint64_t)W * H), s_cam_lin16, mid[0], mid[1], mid[2],
		    mid[3], mid[4], s_cam_dg, ym[0], cm[0], cm[1], yp->width, yp->height, yp->bytesPerRow, cp->width, cp->height,
		    cp->bytesPerRow);
	}
	return (int)(ysum / ((uint64_t)W * H));
}

''')
print('ok')
