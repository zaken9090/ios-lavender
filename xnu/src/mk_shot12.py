"""lavender: a photo at the back sensor's 12 megapixels.

The preview runs the sensor at 2000x1500 (4 x 4 pixels of its 48 million as one): little heat, little noise. A photo of
4032x3024 was that picture enlarged. Now, in good light, the camera thread stops the stream for the photo, writes the
sensor's 4000x3000 table, takes one raw frame and goes back; the preview stands still meanwhile. The exposure is the
preview's, in the new mode's lines; what is left of a difference in brightness the digital gain takes.

The raw frame (15,000,000 bytes) goes into the 16 MB between the GPU pool (whole 64 MB chunks) and iOS's RAM, which nothing
else uses. The picture is converted by the CPU as any other, into the surface; the CPP cleans it in four overlapping tiles
through its two buffers. White balance, exposure and focus do not learn from this frame.

A photo within half a second of the one before (the Camera app's burst) is the 2000x1500 one too: it takes 40 ms, not 600.

In the dark (sensor gain over lv_shot_gain) the photo stays the 2000x1500 one: its pixels gather four times the light.

boot-args: lv_shot=0 never; lv_shot_gain (32nds, 128 = 4x); lv_shot_skip: frames left out before the first one taken (0);
lv_shot_y, lv_shot_c: the noise reduction's widths, percent of the preview's.

usage: python mk_shot12.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


C = f'{tree}/bsd/dev/sweet_cam.c'
I = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'

patch(C, '''static void
cam_live_run(void)
{''', '''/*
 * lavender (mk_shot12.py): one raw frame of the back sensor's 4000x3000 mode. The camera thread takes it between two
 * frames of the preview.
 */
#define SH_BUF          (16u << 20)
static volatile UInt32 sh_state;                /* 0 idle, 1 asked for, 2 being taken, 3 there, 4 failed */
static uint32_t sh_w, sh_h, sh_stride;

static uint64_t
sh_pa(void)
{
	extern unsigned long gPhysBase;         /* iOS's RAM starts here; the GPU pool below it has whole 64 MB chunks */
	const uint64_t pool = 0xA1000000ull, base = (uint64_t)gPhysBase;
	if (base < pool || base > 0xC0000000ull || ((base - pool) & ((64u << 20) - 1)) < SH_BUF) {
		return 0;
	}
	return base - SH_BUF;
}

static void
cam_wm0(uint64_t pa)
{
	wr(cr_vfe, 0x0a4, (uint32_t)pa);
	wr(cr_vfe, 0x0ac, (uint32_t)pa);
	wr(cr_vfe, 0x4ac, 2);
}

static void
cam_irq_clear(void)
{
	wr(cr_vfe, 0x064, 0xffffffffu);
	wr(cr_vfe, 0x068, 0xffffffffu);
	wr(cr_vfe, 0x058, 1);
}

/* the last frame ends: no more start of frame, the write master idle */
static void
cam_quiet(uint32_t ms)
{
	for (uint32_t t = 0; t < ms && (rd(cr_ispif, 0x2d0) & 0xf) != 0xf; t++) {
		IOSleep(1);
	}
	IOSleep(2);
}

/* exposure (lines) and analog gain (0x20 = 1x) of the preview changed by ev (1/256 stops), at most max lines */
static void
cam_ev(uint32_t exp, uint32_t gain, int32_t ev, uint32_t max, uint32_t *e, uint32_t *g)
{
	static const uint16_t frac[9] = { 256, 279, 304, 332, 362, 395, 431, 470, 512 };        /* 2^(n/8) */
	int32_t whole = ev >> 8;
	const uint32_t f = (uint32_t)ev & 255;
	uint64_t t = (uint64_t)exp * gain * (frac[f / 32] + (frac[f / 32 + 1] - frac[f / 32]) * (f % 32) / 32u) / 256;
	whole = whole > 5 ? 5 : whole < -8 ? -8 : whole;
	t = whole >= 0 ? t << whole : t >> -whole;
	uint64_t n = t / gain;
	if (ev < 0 && gain > 0x20) {            /* darker: the gain goes first */
		n = t / 0x20 < exp ? t / 0x20 : exp;
	}
	n = n < 4 ? 4 : n > max ? max : n;
	t = t / n;
	*e = (uint32_t)n;
	*g = (uint32_t)(t < 0x20 ? 0x20 : t > 0x200 ? 0x200 : t);
}

#define SH_MAX          9
static uint32_t sh_n;
static int32_t sh_ev[SH_MAX];

/* a marker in the frame's last bytes: still there at frame done: not written (whole) */
static bool
sh_mark(uint64_t pa, uint32_t bytes, bool set)
{
	static vm_offset_t va;
	const uint64_t last = pa + bytes - 8, page = last & ~(uint64_t)PAGE_MASK;
	if (va == 0) {
		va = ml_io_map(page, PAGE_SIZE);
	}
	volatile uint64_t *p = (volatile uint64_t *)(va + (vm_offset_t)(last - page));
	if (set) {
		*p = RDI_MARK;
		__asm__ volatile ("dsb sy" ::: "memory");
	}
	return *p == RDI_MARK;
}

/*
 * Frames of the stream go into the buffer one by one: the write master drops all others (its frame pattern, changed at a
 * start of frame, holds from the next one on). The stream starts with the first frame wanted: a pattern that began with
 * nothing to write left the first frame out. The exposure of the next frame is written when one is there.
 */
static bool
cam_shot(uint32_t lres, uint32_t exp, uint32_t gain, uint64_t back)
{
	const uint64_t pa = sh_pa(), t0 = mach_absolute_time();
	uint64_t t1, t2, t3, n1, n2, n3;
	uint32_t vts = 0, got = 0, ovf = 0, lost = 0, skip = 0, e, g;
	const uint32_t n = sh_n;
	int bad = 0;

	(void)PE_parse_boot_argn("lv_shot_skip", &skip, sizeof(skip));
	vf_stop();
	vf_want_w = 0;                          /* starts again when LavenderIsp asks */
	vf_gen = ~vf_want_gen;
	bad += cam_write_table(&cam_stop, "stop");
	cam_quiet(60);
	const uint8_t *o = cam_data + 0xae238;
	sh_w = le16(o);
	sh_h = le16(o + 2);
	sh_stride = sh_w * 10 / 8;
	const bool known = sh_w == 4000 && sh_h == 3000 && cam_mode_load(0);
	t1 = mach_absolute_time();
	if (known) {
		bad += cam_write_table(&cam_mode_tab, "mode");
		(void)cam_reg(1, cam_addr, 0x0340, 2, 2, &vts);
		if (vts < 100 || vts >= 0x8000) {
			vts = 3210;
		}
		const uint32_t base = (uint32_t)((uint64_t)exp * vts / cam_live_vts);
		cam_ev(base, gain, sh_ev[0], vts - 16, &e, &g);
		(void)cam_live_expose(e, g);
		wr(cr_vfe, 0x0c4, skip == 0 ? 0xffffffffu : 0);
		(void)sh_mark(pa, sh_stride * sh_h, true);
		cam_wm0(pa);
		cam_irq_clear();
		bad += cam_write_table(&cam_start, "start");
		t1 = mach_absolute_time();
		uint32_t phase = skip == 0, sofs = 0, need = skip, idle = 0;
		while (got < n && idle < 1000 && cam_live_on) {
			const uint32_t s0 = rd(cr_vfe, 0x06c), s1 = rd(cr_vfe, 0x070);
			wr(cr_vfe, 0x064, s0);
			wr(cr_vfe, 0x068, s1);
			wr(cr_vfe, 0x058, 1);
			ovf += (s1 >> 9) & 1;
			if (phase == 2 && ((s0 >> 8) & 1)) {    /* the frame is there */
				if (ovf != 0) {
					break;
				}
				phase = 0;
				sofs = 0;
				need = 0;
				if (sh_mark(pa, sh_stride * sh_h, false)) {
					lost++;                  /* once more */
					continue;
				}
				got++;
				need = 2;
				idle = 0;
				if (got < n) {
					cam_ev(base, gain, sh_ev[got], vts - 16, &e, &g);
					(void)cam_live_expose(e, g);
				}
				OSMemoryBarrier();
				sh_state = 3;
			}
			if (s1 & (1u << 29)) {
				sofs++;
				if (phase == 1) {                /* it is being written now; the ones after it are not */
					wr(cr_vfe, 0x0c4, 0);
					wr(cr_vfe, 0x4ac, 2);
					phase = 2;
				} else if (phase == 0 && sofs >= need && sh_state == 2) {
					(void)sh_mark(pa, sh_stride * sh_h, true);
					wr(cr_vfe, 0x0c4, 0xffffffffu);
					wr(cr_vfe, 0x4ac, 2);
					phase = 1;
				}
			}
			if (sh_state == 0) {
				break;                  /* nobody waits any more */
			}
			idle++;
			IOSleep(1);
		}
		bad += cam_write_table(&cam_stop, "stop");
		cam_quiet(60);
	}
	t2 = mach_absolute_time();
	if (got < n) {
		(void)OSCompareAndSwap(2, 4, &sh_state);
	}
	/* the last picture is converted while the preview comes back */
	if (!cam_mode_load(lres)) {
		printf("LV CAM: shot: mode %u has no table\\n", lres);
	}
	bad += cam_write_table(&cam_mode_tab, "mode");
	(void)cam_live_expose(exp, gain);
	wr(cr_vfe, 0x0c4, 0xffffffffu);
	cam_wm0(back);
	cam_irq_clear();
	bad += cam_write_table(&cam_start, "start");
	t3 = mach_absolute_time();
	absolutetime_to_nanoseconds(t1 - t0, &n1);
	absolutetime_to_nanoseconds(t2 - t1, &n2);
	absolutetime_to_nanoseconds(t3 - t2, &n3);
	printf("LV CAM: shot %ux%u at 0x%llx: %u of %u taken (lost %u, overflow %u, errors %d, frame %u lines, the last one's exposure %u gain "
	    "0x%x); there %llu ms, stream %llu ms, back %llu ms\\n", sh_w, sh_h, pa, got, n, lost, ovf, bad, vts, known ? e : 0, known ? g : 0,
	    n1 / 1000000, n2 / 1000000, n3 / 1000000);
	return got == n;
}

static bool
sh_wait(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *stride)
{
	for (uint32_t t = 0; t < 1200 && sh_state != 0 && sh_state < 3; t += 2) {
		if (t >= 500 && OSCompareAndSwap(1, 0, &sh_state)) {
			return false;           /* the camera thread did not take it on */
		}
		IOSleep(2);
	}
	if (sh_state != 3) {
		sh_state = 0;
		return false;
	}
	*pa = sh_pa();
	*w = sh_w;
	*h = sh_h;
	*stride = sh_stride;
	return true;
}

/* asks for n frames, ev[] their exposure against the preview's (1/256 stops), and waits for the first; lv_cam_shot_next:
 * the buffer is free, waits for the next one; lv_cam_shot_done: free, no more */
bool lv_cam_shot(uint32_t n, const int32_t *ev, uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *stride);
bool lv_cam_shot_next(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *stride);
void lv_cam_shot_done(void);
bool
lv_cam_shot(uint32_t n, const int32_t *ev, uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *stride)
{
	static int32_t on = -1;
	static uint32_t most = 128;
	if (on < 0) {
		on = 1;
		(void)PE_parse_boot_argn("lv_shot", &on, sizeof(on));
		(void)PE_parse_boot_argn("lv_shot_gain", &most, sizeof(most));
	}
	if (!on || !cam_live_up || cam_front || cam_res != 2 || cam_live_want_gain > most || sh_pa() == 0 || cam_data == NULL ||
	    n == 0 || n > SH_MAX || sh_state != 0) {
		return false;
	}
	sh_n = n;
	for (uint32_t i = 0; i < n; i++) {
		sh_ev[i] = ev[i];
	}
	OSMemoryBarrier();
	sh_state = 1;
	return sh_wait(pa, w, h, stride);
}

bool
lv_cam_shot_next(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *stride)
{
	OSMemoryBarrier();
	return OSCompareAndSwap(3, 2, &sh_state) && sh_wait(pa, w, h, stride);
}

void
lv_cam_shot_done(void)
{
	OSMemoryBarrier();
	sh_state = 0;
}

/* the preview's own frames at another exposure (a series where the 12 megapixels are not used); ev 0 ends it */
void lv_cam_live_bias(int32_t ev);
void
lv_cam_live_bias(int32_t ev)
{
	static uint32_t exp, gain;
	if (exp == 0) {
		exp = cam_live_want_exp;
		gain = cam_live_want_gain;
	}
	uint32_t e = exp, g = gain;
	if (ev != 0) {
		cam_ev(exp, gain, ev, cam_live_vts - 16, &e, &g);
	} else {
		exp = 0;
	}
	if (e != cam_live_want_exp || g != cam_live_want_gain) {
		const uint32_t seq = cam_live_seq;
		cam_live_want_exp = e;
		cam_live_want_gain = g;
		for (uint32_t t = 0; ev != 0 && t < 400 && cam_live_up && cam_live_seq - seq < 4; t += 2) {
			IOSleep(2);
		}
	}
}

static void
cam_live_run(void)
{''')
patch(C, '''		if (done >= 2) {                /* started before the RDI's first frames, the RDI gave none */
			vf_service();
		}
''', '''		if (done >= vfrom) {            /* started before the RDI's first frames, the RDI gave none */
			vf_service();
		}
		if (done >= 2 && OSCompareAndSwap(1, 2, &sh_state)) {  /* (mk_shot12.py) */
			(void)cam_shot(lres, exp, gain, cr_bufs_pa[bprog]);
			vfrom = done + 2;
			continue;
		}
''')
patch(C, '''	uint32_t sof = 0, done = 0, ovf = 0, said = 0, nset = 0;
	int werr = 0;
	cam_live_up = 1;''', '''	uint32_t sof = 0, done = 0, ovf = 0, said = 0, nset = 0, vfrom = 2;
	int werr = 0;
	cam_live_up = 1;''')

# ---------------------------------------------------------------- LavenderIsp
patch(I, '''static void
isp_vfe_copy(uint8_t *va,''', '''/* ---- lavender (mk_shot12.py): the back sensor's 12 megapixels */
extern "C" bool lv_cam_shot(uint32_t n, const int32_t *ev, uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *stride);
extern "C" bool lv_cam_shot_next(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *stride);
extern "C" void lv_cam_shot_done(void);
static struct {
	const uint8_t *raw;             /* NULL: none */
	uint32_t w, h, stride;
} s_shot;
static uint64_t s_shot_last;            /* the last still's end */

/* the only or the first one of n, then (n 0) the next one */
static void
isp_shot_take(uint32_t w, uint32_t h, uint32_t n, const int32_t *ev)
{
	static uint64_t mpa;
	static const uint8_t *mva;
	uint64_t pa = 0;
	s_shot.raw = NULL;
	if (n == 1 && s_shot_last != 0) {
		uint64_t ns;
		absolutetime_to_nanoseconds(mach_absolute_time() - s_shot_last, &ns);
		if (ns < 500000000ull) {        /* a burst */
			return;
		}
	}
	if (w <= 2560 || w * 3 != h * 4 || s_cam_neon == 0 || 
	    !(n != 0 ? lv_cam_shot(n, ev, &pa, &s_shot.w, &s_shot.h, &s_shot.stride) :
	    lv_cam_shot_next(&pa, &s_shot.w, &s_shot.h, &s_shot.stride))) {
		return;
	}
	if (mva == NULL) {
		IOMemoryDescriptor *md = IOMemoryDescriptor::withAddressRange(pa, 16u << 20,
		    kIODirectionInOut | (kIOCopybackCache << kIOMemoryBufferCacheShift), TASK_NULL);
		IOMemoryMap *map = md != NULL ? md->map(kIOMapCopybackCache) : NULL;
		if (map == NULL) {
			OSSafeReleaseNULL(md);
			lv_cam_shot_done();
			return;
		}
		mva = (const uint8_t *)map->getVirtualAddress();        /* (kept for good, with md) */
		mpa = pa;
	}
	if (mpa != pa) {
		lv_cam_shot_done();
		return;
	}
	sweet_dcache_flush((vm_offset_t)mva, s_shot.stride * s_shot.h);
	s_shot.raw = mva;
}

/* the mean of the raw green above black, 8-bit scale x16, over 96 x 72 cells of the whole picture; clipped ones left out */
static uint32_t
isp_raw_mean(const uint8_t *raw, uint32_t w, uint32_t h, uint32_t stride)
{
	uint32_t sum = 0, n = 0;
	for (uint32_t j = 0; j < 72; j++) {
		const uint8_t *r = raw + (uint64_t)((j * 2 + 1) * h / 144 & ~1u) * stride;
		for (uint32_t i = 0; i < 96; i++) {
			const uint32_t x = ((i * 2 + 1) * w / 192) & ~3u;
			const uint32_t v = (r[(x >> 2) * 5] + r[(x >> 2) * 5 + 2]) / 2;         /* GRBG: G at 0 and 2 */
			if (v < 250) {
				sum += v > 16 ? v - 16 : 0;
				n++;
			}
		}
	}
	return n != 0 ? sum * 16 / n : 0;
}

/* the finished picture through the noise reduction, four tiles that overlap by at least 32 */
static void
isp_shot_clean(uint8_t *va, const struct sweet_surface_plane *yp, const struct sweet_surface_plane *cp, uint32_t W, uint32_t H,
    uint32_t dg)
{
	static uint32_t py, pc;
	if (py == 0) {
		py = 75;
		pc = 200;
		PE_parse_boot_argn("lv_shot_y", &py, sizeof(py));
		PE_parse_boot_argn("lv_shot_c", &pc, sizeof(pc));
	}
	const uint32_t tw = (W / 2 + 32 + 15) & ~15u, th = (H / 2 + 32 + 3) & ~3u, n = tw * th;
	isp_cpp_bufs();
	if (!lv_cam_cpp_enabled() || s_cpp_va[0] == NULL || s_cpp_va[1] == NULL || n * 3 / 2 > ISP_CPP_BUF || tw > W || th > H) {
		return;
	}
	if (s_cpp_when != 0) {
		s_cpp_when = 0;
		(void)lv_cam_cpp_end();
	}
	const uint64_t t0 = mach_absolute_time();
	uint8_t *in = (uint8_t *)(uintptr_t)s_cpp_va[0];
	const uint8_t *out = s_cpp_va[1];
	const uint64_t pl[4] = { s_cpp_pa[0], s_cpp_pa[0] + n, s_cpp_pa[1], s_cpp_pa[1] + n };
	const uint32_t st[2] = { tw, tw };
	uint32_t good = 0;
	lv_cam_cpp_strength(py, pc, pc * 3 / 4);
	/* a tile's input is read before its neighbour's result is written over the shared strip: the strip's outer half stays */
	for (uint32_t k = 0; k < 4; k++) {
		const uint32_t x0 = (k & 1) ? W - tw : 0, y0 = (k & 2) ? H - th : 0;
		for (uint32_t y = 0; y < th; y++) {
			memcpy(in + y * tw, va + yp->offset + (uint64_t)(y0 + y) * yp->bytesPerRow + x0, tw);
		}
		for (uint32_t y = 0; y < th / 2; y++) {
			memcpy(in + n + y * tw, va + cp->offset + (uint64_t)(y0 / 2 + y) * cp->bytesPerRow + x0, tw);
		}
		sweet_dcache_flush((vm_offset_t)in, n * 3 / 2);
		sweet_dcache_flush((vm_offset_t)out, n * 3 / 2);
		if (!lv_cam_cpp_begin(pl, st, tw, th, dg) || !lv_cam_cpp_end()) {
			continue;                       /* this quarter stays as it is */
		}
		good++;
		sweet_dcache_flush((vm_offset_t)out, n * 3 / 2);
		const uint32_t cx = (k & 1) ? W / 2 - x0 : 0, cw = W / 2, cy = (k & 2) ? H / 2 - y0 : 0, ch = H / 2;
		for (uint32_t y = cy; y < cy + ch; y++) {
			memcpy(va + yp->offset + (uint64_t)(y0 + y) * yp->bytesPerRow + x0 + cx, out + y * tw + cx, cw);
		}
		for (uint32_t y = cy / 2; y < (cy + ch) / 2; y++) {
			memcpy(va + cp->offset + (uint64_t)(y0 / 2 + y) * cp->bytesPerRow + x0 + cx, out + n + y * tw + cx, cw);
		}
	}
	lv_cam_cpp_strength(100, 100, 100);
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	LOG("shot: %u of 4 tiles of %ux%u through the CPP in %llu us", good, tw, th, ns / 1000);
}

static void
isp_vfe_copy(uint8_t *va,''')
patch(I, '''	if (cview != NULL && (uint64_t)rs * rh <= (4u << 20)) {
		sweet_dcache_flush((vm_offset_t)cview, (unsigned)((uint64_t)rs * rh));
		raw = cview;
	}
''', '''	if (cview != NULL && (uint64_t)rs * rh <= (4u << 20)) {
		sweet_dcache_flush((vm_offset_t)cview, (unsigned)((uint64_t)rs * rh));
		raw = cview;
	}
	/* lavender (mk_shot12.py): the photo's own raw frame, as bright as the preview's last one */
	const bool shot = s_shot.raw != NULL;
	uint32_t dgain = s_cam_dg;
	if (shot) {
		const uint32_t a = isp_raw_mean(raw, rw, rh, rs), b = isp_raw_mean(s_shot.raw, s_shot.w, s_shot.h, s_shot.stride);
		if (a >= 16 && b >= 16) {
			const uint64_t g = (uint64_t)s_cam_dg * a / b;
			dgain = (uint32_t)MAX(MIN(g, s_cam_dg * 4ull), 256ull);
		}
		LOG("shot: raw green %u/16, the preview's %u/16: digital gain %u/256 (%u)", b, a, dgain, s_cam_dg);
		raw = s_shot.raw;
		rw = s_shot.w;
		rh = s_shot.h;
		rs = s_shot.stride;
	}
''')
patch(I, '''	int64_t gg = (int64_t)s_cam_dg << 8, gr = (int64_t)s_cam_dg * s_cam_wb_r, gb = (int64_t)s_cam_dg * s_cam_wb_b;''',
      '''	int64_t gg = (int64_t)dgain << 8, gr = (int64_t)dgain * s_cam_wb_r, gb = (int64_t)dgain * s_cam_wb_b;''')
patch(I, '''		    still ? nonr : s_isp_nr);''', '''		    still || (shot && lv_cam_cpp_enabled()) ? nonr : s_isp_nr);''')
patch(I, '''	const bool hw = !still && isp_vfe_fill(''', '''	const bool hw = !still && !shot && isp_vfe_fill(''')
patch(I, '''	if (an != 0 && asumY != 0) {
		uint64_t my''', '''	if (!shot && an != 0 && asumY != 0) {
		uint64_t my''')
patch(I, '''	if (gn != 0) {
		s_cam_lin16 =''', '''	if (!shot && gn != 0) {
		s_cam_lin16 =''')
patch(I, '''	bool awb_grey = false;
	if (s_cam_awb && awn >= 256) {''', '''	bool awb_grey = false;
	if (!shot && s_cam_awb && awn >= 256) {''')
patch(I, '''	if (still) {                            /* (mk_cppstill.py) */
''', '''	if (shot) {                             /* (mk_shot12.py) */
		isp_shot_clean(va, yp, cp, W, H, dgain);
	}
	if (still) {                            /* (mk_cppstill.py) */
''')
patch(I, '''		if ((s_isp_frames == 2 ? isp_fill_camera(si) : -1) < 0) {
			isp_fill_pattern(si, fno);
		}
''', '''		if (s_isp_frames == 2) {
			static const int32_t even = 0;
			isp_shot_take(w, h, 1, &even);  /* (mk_shot12.py) */
		}
		if ((s_isp_frames == 2 ? isp_fill_camera(si) : -1) < 0) {
			isp_fill_pattern(si, fno);
		}
		if (s_shot.raw != NULL) {
			s_shot.raw = NULL;
			lv_cam_shot_done();
		}
		s_shot_last = mach_absolute_time();
''')
print("ok")
