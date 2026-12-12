"""lavender: the camera's own frames in the iOS preview, stage B (patch 1400).

Stage A (mk_isp11.py) proved the path with a test pattern. Now the sensor streams while H10ISP's camera runs:
- bsd/dev/sweet_cam.c: a live mode of the lv:camraw path (cam_mode 2): the main S5KGM1 in mode 2 (2000x1500 RAW10,
  30 fps) or the front OV13855 in mode 1 (2112x1568), CSIPHY -> CSID -> ISPIF -> VFE0 RDI0 into one buffer, the write
  master re-armed with a register update at every start of frame; frames counted; exposure / gain from the consumer's
  luma (a simple AE) written over CCI by the same thread. lv_cam_live_start / _stop / _frame / _ae.
- LavenderIsp.cpp: sel 58 starts the live camera of the channel (0 back, 2 front), sel 59 / close stops it; every
  frame tick debayers the latest raw frame into the 420v / 420f buffer (nearest 2x2 Bayer cell per output pixel, the
  8 high bits, black level, white-balance gains, a gamma table, BT.601 full or video range), luma mean -> AE.
  lv_isp_frames: 2 camera (default), 1 test pattern, 0 none. lv_cam_wb_r / lv_cam_wb_b: gains in 1/256 (346 / 561,
  the grey-world gains of run cr1212c).

usage: python mk_camlive.py XNU_TREE   (after mk_isp12.py)
"""
import sys

tree = sys.argv[1]

# ---------------------------------------------------------------- sweet_cam.c
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()


def sub(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static unsigned cam_mode;               /* 0 lv:camid; 1 lv:camraw */''',
    '''static unsigned cam_mode;               /* 0 lv:camid; 1 lv:camraw; 2 live for the ISP emulation (mk_camlive.py) */''')

sub('''/* mclk3 at 24 MHz: MMPLL10 at 576 MHz, divided by 24 */''', '''/*
 * lavender (mk_camlive.py): live frames for the ISP emulation (LavenderIsp.cpp). The sensor streams into the RDI
 * buffer until lv_cam_live_stop; the consumer reads the latest frame (no copy: a frame may tear while the next one
 * is written) and reports its luma for the exposure.
 */
static volatile uint32_t cam_live_on, cam_live_seq, cam_live_up;
static volatile uint32_t cam_live_want_exp = 1000, cam_live_want_gain = 0x40, cam_live_vts = 1516;

void lv_cam_live_start(unsigned front);
void lv_cam_live_stop(void);
int lv_cam_live_frame(const uint8_t **raw, uint32_t *w, uint32_t *h, uint32_t *stride, uint32_t *seq, uint32_t *front);
void lv_cam_live_ae(uint32_t mean);

static int
cam_live_expose(uint32_t exp, uint32_t gain)
{
	if (cam_front) {
		/* OV13855: exposure 0x3500..0x3502 in 1/16 lines, gain 0x3508/0x3509 (0x80 = 1x) */
		uint8_t e[5] = { 0x35, 0x00, (uint8_t)(exp >> 12), (uint8_t)(exp >> 4), (uint8_t)(exp << 4) };
		uint8_t g[4] = { 0x35, 0x08, (uint8_t)((gain * 4) >> 8), (uint8_t)(gain * 4) };
		return cci_write(1, 0x36, e, 5) | cci_write(1, 0x36, g, 4) << 4;
	} else {
		uint8_t e[4] = { 0x02, 0x02, (uint8_t)(exp >> 8), (uint8_t)exp }, g[4] = { 0x02, 0x04, (uint8_t)(gain >> 8), (uint8_t)gain };
		return cci_write(1, 0x10, e, 4) | cci_write(1, 0x10, g, 4) << 4;
	}
}

static void
cam_live_run(void)
{
	uint32_t id = 0;
	if (cam_front ? (cam_reg(1, 0x36, 0x300a, 2, 3, &id) != 0 || id != 0x00d855) :
	    (cam_reg(1, 0x10, 0x0000, 2, 2, &id) != 0 || id != 0x08d1)) {
		printf("LV CAM: live: the %s sensor does not answer (id %04x)\\n", cam_front ? "front" : "main", id);
		return;
	}
	int bad = cam_write_table(&cam_init, "init") + cam_write_table(&cam_mode_tab, "mode");
	uint32_t exp = cam_live_want_exp, gain = cam_live_want_gain, ae = 1, e0 = 0, g0 = 0, e1 = 0, g1 = 0;
	(void)PE_parse_boot_argn("lv_cam_ae", &ae, sizeof(ae));
	(void)cam_reg(1, cam_addr, cam_front ? 0x3500 : 0x0202, 2, cam_front ? 3 : 2, &e0);
	(void)cam_reg(1, cam_addr, cam_front ? 0x3508 : 0x0204, 2, 2, &g0);
	if (ae) {
		cam_live_expose(exp, gain);
	}
	(void)cam_reg(1, cam_addr, cam_front ? 0x3500 : 0x0202, 2, cam_front ? 3 : 2, &e1);
	(void)cam_reg(1, cam_addr, cam_front ? 0x3508 : 0x0204, 2, 2, &g1);
	uint32_t vts = 0;
	(void)cam_reg(1, cam_addr, cam_front ? 0x380e : 0x0340, 2, 2, &vts);
	if (vts > 100 && vts < 0x8000) {
		cam_live_vts = vts;
	}
	printf("LV CAM: live: the table's exposure 0x%x gain 0x%x; after ours (ae %u) 0x%x 0x%x; frame %u lines\\n", e0, g0, ae, e1, g1,
	    vts);
	if (!cam_rdi_on()) {
		printf("LV CAM: live: no RDI path\\n");
		return;
	}
	wr(cr_vfe, 0x0c4, 0xffffffffu);         /* every frame of the 32 (lv:camraw wrote one: 1 frame/s) */
	wr(cr_vfe, 0x4ac, 2);
	bad += cam_write_table(&cam_start, "start");
	printf("LV CAM: live: %s camera streaming %ux%u (%d table errors)\\n", cam_front ? "front" : "main", RDI_W, RDI_H, bad);
	uint64_t t0 = mach_absolute_time();
	uint32_t sof = 0, done = 0, ovf = 0, said = 0, nset = 0;
	int werr = 0;
	cam_live_up = 1;
	while (cam_live_on) {
		uint32_t s0 = rd(cr_vfe, 0x06c), s1 = rd(cr_vfe, 0x070);
		wr(cr_vfe, 0x064, s0);
		wr(cr_vfe, 0x068, s1);
		wr(cr_vfe, 0x058, 1);
		uint32_t is = rd(cr_ispif, 0x21c);
		wr(cr_ispif, 0x230, is);
		wr(cr_ispif, 0x01c, 1);
		ovf += (s1 >> 9) & 1;
		if (s0 & (1u << 8)) {
			done++;
			cam_live_seq++;
		}
		if (s1 & (1u << 29)) {          /* start of frame: the write master again for the next one */
			sof++;
			wr(cr_vfe, 0x0a4, (uint32_t)cr_buf_pa);
			wr(cr_vfe, 0x0ac, (uint32_t)cr_buf_pa);
			wr(cr_vfe, 0x4ac, 2);
		}
		if (ae && (exp != cam_live_want_exp || gain != cam_live_want_gain)) {
			exp = cam_live_want_exp;
			gain = cam_live_want_gain;
			werr |= cam_live_expose(exp, gain);
			nset++;
		}
		uint64_t ns = 0;
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		if (ns / 1000000000ull >= said + 5) {
			said = (uint32_t)(ns / 1000000000ull);
			uint32_t re = 0, rg = 0;
			(void)cam_reg(1, cam_addr, cam_front ? 0x3500 : 0x0202, 2, cam_front ? 3 : 2, &re);
			(void)cam_reg(1, cam_addr, cam_front ? 0x3508 : 0x0204, 2, 2, &rg);
			printf("LV CAM: live: %u s: start of frame %u, frames written %u, overflow %u; exposure %u gain 0x%x (%u writes, "
			    "errors 0x%x; the sensor has 0x%x 0x%x)\\n", said, sof, done, ovf, exp, gain, nset, werr, re, rg);
		}
		IOSleep(2);
	}
	cam_live_up = 0;
	(void)cam_write_table(&cam_stop, "stop");
	IOSleep(50);
	(void)cam_rdi_off();
	printf("LV CAM: live: stopped: start of frame %u, frames written %u, overflow %u\\n", sof, done, ovf);
}

/* mclk3 at 24 MHz: MMPLL10 at 576 MHz, divided by 24 */''')

sub('''		if (cam_mode) {
			cam_raw_run();''', '''		if (cam_mode == 2) {
			cam_live_run();
		} else if (cam_mode) {
			cam_raw_run();''')

sub('''	if (!OSCompareAndSwap(0, 1, &cam_busy)) {
		printf("LV CAM: still running\\n");
		return;
	}
	while (*arg == ' ') {''', '''	if (!OSCompareAndSwap(0, 1, &cam_busy)) {
		if (cam_live_up && cr_buf_pa != 0) {    /* (mk_camlive.py) the live frame, as it is in the buffer now */
			printf("LV CAM: live: the frame buffer now (frame %u)\\n", cam_live_seq);
			lv_usb_shot_raw(cr_buf_pa, RDI_W, RDI_H, RDI_STRIDE);
			return;
		}
		printf("LV CAM: still running\\n");
		return;
	}
	while (*arg == ' ') {''')

s += '''
#ifdef ARM64_BOARD_CONFIG_SWEET
/* lavender (mk_camlive.py) */
void
lv_cam_live_start(unsigned front)
{
	thread_t thread;

	if (!OSCompareAndSwap(0, 1, &cam_busy)) {
		printf("LV CAM: live: the camera is busy\\n");
		return;
	}
	unsigned res = front ? 1 : 2;
	if (cam_res != res || cam_front != front) {
		cam_res = res;
		cam_front = front;
		cam_addr = front ? 0x36 : 0x10;
		if (cam_lib != NULL) {
			kfree_data(cam_lib, (vm_size_t)cam_lib_size);
			cam_lib = NULL;
		}
	}
	cam_mode = 2;
	cam_live_seq = 0;
	cam_live_on = 1;
	if (kernel_thread_start(cam_thread, NULL, &thread) == KERN_SUCCESS) {
		thread_set_thread_name(thread, "lv_cam_live");
		thread_deallocate(thread);
	} else {
		cam_live_on = 0;
		cam_busy = 0;
	}
}

void
lv_cam_live_stop(void)
{
	cam_live_on = 0;
}

int
lv_cam_live_frame(const uint8_t **raw, uint32_t *w, uint32_t *h, uint32_t *stride, uint32_t *seq, uint32_t *front)
{
	if (!cam_live_up || cam_live_seq == 0 || cr_buf == 0) {
		return -1;
	}
	*raw = (const uint8_t *)cr_buf;
	*w = RDI_W;
	*h = RDI_H;
	*stride = RDI_STRIDE;
	*seq = cam_live_seq;
	*front = cam_front;
	return 0;
}

/* a simple AE: exposure first (up to lv_cam_maxexp lines), then gain; luma target 110 of 255 */
void
lv_cam_live_ae(uint32_t mean)
{
	uint32_t maxexp = cam_live_vts - 16;    /* the whole frame */
	(void)PE_parse_boot_argn("lv_cam_maxexp", &maxexp, sizeof(maxexp));
	uint32_t m = mean ? mean : 1;
	uint64_t total = (uint64_t)cam_live_want_exp * cam_live_want_gain;     /* exposure x gain (gain 0x20 = 1x) */
	uint64_t want = total * 110 / m;
	if (m > 95 && m < 125) {
		return;
	}
	want = (total * 3 + want) / 4;                  /* a quarter of the way per step */
	uint64_t lo = 4ull * 0x20, hi = (uint64_t)maxexp * (cam_front ? 0x1f0 : 0x200);      /* OV13855 15.5x, S5KGM1 16x */
	want = want < lo ? lo : want > hi ? hi : want;
	uint32_t lines = (uint32_t)(want / 0x20), gain = 0x20;
	if (lines > maxexp) {
		lines = maxexp;
		gain = (uint32_t)(want / lines);
	}
	cam_live_want_exp = lines;
	cam_live_want_gain = gain;
}
#endif
'''
open(path, 'w', newline='\n').write(s)

# ---------------------------------------------------------------- LavenderIsp.cpp
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()

sub('''extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);
''', '''extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);
/* (mk_camlive.py) bsd/dev/sweet_cam.c */
extern "C" void lv_cam_live_start(unsigned front);
extern "C" void lv_cam_live_stop(void);
extern "C" int lv_cam_live_frame(const uint8_t **raw, uint32_t *w, uint32_t *h, uint32_t *stride, uint32_t *seq, uint32_t *front);
extern "C" void lv_cam_live_ae(uint32_t mean);
static uint32_t s_cam_wb_r = 346, s_cam_wb_b = 561;     /* 1/256: the grey-world gains of run cr1212c */
static uint8_t s_cam_gamma[256];
static uint32_t s_cam_seq_lines = ~0u;
static uint32_t s_cam_dg = 1024;        /* digital gain, 1/256 (x4 to start); the ISP's part of the AE */
''')

sub('''static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)''', '''/*
 * (mk_camlive.py) the latest raw frame into a 4:2:0 two-plane buffer: one 2x2 Bayer cell per output pixel (nearest),
 * the 8 high bits of RAW10 (4 pixels in 5 bytes), black 16, white balance, gamma, BT.601. Returns the luma mean or -1.
 */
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
	static uint32_t colb[4096];                     /* raw byte of the cell's left pixel per output column */
	static uint32_t colw;
	if (W > 4096) {
		W = 4096;
	}
	if (colw != W || colb[W - 1] == 0) {
		for (uint32_t x = 0; x < W; x++) {
			uint32_t rx = ((uint64_t)x * rw / W) & ~1u;
			colb[x] = ((rx >> 2) * 5 + (rx & 3)) | (rx & 3) << 24;  /* rx even: rx + 1 is the next byte (same group) */
		}
		colw = W;
	}
	/* Bayer: main GRBG (G R / B G), front BGGR (B G / G R) */
	uint64_t ysum = 0;
	int64_t gg = (int64_t)s_cam_dg << 8, gr = (int64_t)s_cam_dg * s_cam_wb_r, gb = (int64_t)s_cam_dg * s_cam_wb_b;
	for (uint32_t y = 0; y < H; y++) {
		uint32_t ry = ((uint64_t)y * rh / H) & ~1u;
		/* the two raw lines into cached memory first: the RDI buffer is uncached, byte reads cost ~90 ns each */
		static uint8_t lines[2][8192];
		static uint32_t have = ~0u;
		if (have != ry || seq != s_cam_seq_lines) {
			uint32_t n = rs < sizeof(lines[0]) ? rs : (uint32_t)sizeof(lines[0]);
			memcpy(lines[0], raw + (uint64_t)ry * rs, n);
			memcpy(lines[1], raw + (uint64_t)(ry + 1) * rs, n);
			have = ry;
			s_cam_seq_lines = seq;
		}
		const uint8_t *r0 = lines[0], *r1 = lines[1];
		uint8_t *yo = va + yp->offset + (uint64_t)y * yp->bytesPerRow;
		uint8_t *co = (y & 1) ? NULL : va + cp->offset + (uint64_t)(y / 2) * cp->bytesPerRow;
		for (uint32_t x = 0; x < W; x++) {
			uint32_t b = colb[x];
			uint32_t k = b >> 24, l = (b & 0xffffff) - k + 4;      /* k: the pixel in its group of 4; l: the low bits' byte */
			b &= 0xffffff;
			int p00 = r0[b] << 2 | ((r0[l] >> (2 * k)) & 3), p01 = r0[b + 1] << 2 | ((r0[l] >> (2 * k + 2)) & 3);
			int p10 = r1[b] << 2 | ((r1[l] >> (2 * k)) & 3), p11 = r1[b + 1] << 2 | ((r1[l] >> (2 * k + 2)) & 3);
			int R, G, B;
			if (front) {
				B = p00; G = (p01 + p10) >> 1; R = p11;
			} else {
				G = (p00 + p11) >> 1; R = p01; B = p10;
			}
			R = (int)(((R - 64) * gr) >> 18);         /* 10 bits, black 64, digital gain x white balance -> 8 bits */
			G = (int)(((G - 64) * gg) >> 18);
			B = (int)(((B - 64) * gb) >> 18);
			R = s_cam_gamma[R < 0 ? 0 : R > 255 ? 255 : R];
			G = s_cam_gamma[G < 0 ? 0 : G > 255 ? 255 : G];
			B = s_cam_gamma[B < 0 ? 0 : B > 255 ? 255 : B];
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
		LOG("camera frame %u: raw %u (%ux%u) -> %ux%u %s in %llu ms, luma %llu; raw mid %02x %02x %02x %02x %02x, "
		    "digital gain %u/256, out mid Y %u Cb %u Cr %u (planes %ux%u bpr %u, %ux%u bpr %u)", n, seq, rw, rh, W, H, full ? "420f" : "420v",
		    ns / 1000000, ysum / ((uint64_t)W * H), mid[0], mid[1], mid[2], mid[3], mid[4], s_cam_dg, ym[0], cm[0], cm[1], yp->width,
		    yp->height, yp->bytesPerRow, cp->width, cp->height, cp->bytesPerRow);
	}
	return (int)(ysum / ((uint64_t)W * H));
}

static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)''')

sub('''		if (si != NULL) {
			isp_fill_pattern(si, fno);
		}''', '''		if (si != NULL) {
			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
			if (mean < 0) {
				isp_fill_pattern(si, fno);      /* (no camera frame yet: the pattern) */
			} else if (fno % 4 == 0) {
				lv_cam_live_ae((uint32_t)mean);
				/* digital gain: an eighth of the way to luma 110 per step, x1..x64 */
				if (mean < 95 || mean > 125) {
					uint64_t want = (uint64_t)s_cam_dg * 110 / (uint32_t)(mean ? mean : 1);
					want = (s_cam_dg * 7ull + want) / 8;
					s_cam_dg = (uint32_t)(want < 256 ? 256 : want > 16384 ? 16384 : want);
				}
			}
		}''')

sub('''static uint32_t s_isp_frames = 1;       /* lv_isp_frames: 1 test pattern, 0 off */''',
    '''static uint32_t s_isp_frames = 2;       /* lv_isp_frames: 2 the camera (mk_camlive.py), 1 test pattern, 0 off */''')

sub('''		s_isp_run = 1;
		LOG("t=%u camera started: test-pattern frames at %u fps", isp_ms(), s_isp_fps);''', '''		s_isp_run = 1;
		if (s_isp_frames == 2) {
			uint32_t front = args->scalarInputCount >= 1 && args->scalarInput[0] == 2 ? 1 : 0;
			(void)PE_parse_boot_argn("lv_cam_live_front", &front, sizeof(front));       /* test: the front sensor on any channel */
			lv_cam_live_start(front);
		}
		LOG("t=%u camera started (channel %llu): %s frames at %u fps", isp_ms(),
		    args->scalarInputCount >= 1 ? (unsigned long long)args->scalarInput[0] : 0ull,
		    s_isp_frames == 2 ? "sensor" : "test-pattern", s_isp_fps);''')

sub('''static void
isp_stop_frames(void)
{
	s_isp_run = 0;''', '''static void
isp_stop_frames(void)
{
	if (s_isp_run && s_isp_frames == 2) {
		lv_cam_live_stop();
	}
	s_isp_run = 0;''')

sub('''	PE_parse_boot_argn("lv_isp_fps", &s_isp_fps, sizeof(s_isp_fps));
''', '''	PE_parse_boot_argn("lv_isp_fps", &s_isp_fps, sizeof(s_isp_fps));
	PE_parse_boot_argn("lv_cam_wb_r", &s_cam_wb_r, sizeof(s_cam_wb_r));
	PE_parse_boot_argn("lv_cam_wb_b", &s_cam_wb_b, sizeof(s_cam_wb_b));
''')
open(path, 'w', newline='\n').write(s)
print('mk_camlive: ok')
