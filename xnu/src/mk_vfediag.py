"""lavender: DIAG lv:vfe - the VFE's pixel path beside the live RDI stream (hardware ISP work).

While the live camera streams (RDI0 -> write master 0, the NEON conversion as before), lv:vfe sets up the other
path of the same VFE: ISPIF PIX0 from the same CSID CID, CAMIF, the pixel pipeline, the viewfinder scaler and two
write masters (WM2 Y, WM3 CbCr, NV12) into a buffer of its own, so the pipeline's modules can be tried from the
host without a kernel build. Commands (run by the live camera thread between two polls):
  lv:vfe on W H [LENS COLOR ZOOM PAT] path on, NV12 W x H, module enables (default 0 0 0x1ff), Bayer pattern
  lv:vfe w OFF VAL [OFF VAL ...]    register writes, then REG_UPDATE (pixel)
  lv:vfe rd OFF [N]                 read N registers
  lv:vfe dl BANK N V0 STEP          a 32-bit table: N words V0 + i * STEP into DMI bank BANK
  lv:vfe dt BANK N V0 V1 ...        a 32-bit table from the command (the rest of the N words = the last one)
  lv:vfe gam K                      gamma banks 0x11a/0x11c/0x11e: K 0 identity, 1 the NEON path's curve
  lv:vfe st                         counters (pixel start of frame, write master done, errors) since the last st
  lv:vfe shot                       the next whole frame is kept (frame drop pattern 0) and goes to the host
  lv:vfe send                       the buffer as it is now to the host
  lv:vfe x OOOVVVVVVVV ...          stage register writes (x0: empty), at once; lv:vfe rp [A B]: write them
  lv:vfe go                         writing every frame again
  lv:vfe off                        path off (also when the stream stops)

usage: python mk_vfediag.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


C = f'{tree}/bsd/dev/sweet_cam.c'
U = f'{tree}/bsd/dev/sweet_usb.c'

patch(C, '''static void
cam_live_run(void)
{''', r'''/* lavender (mk_vfediag.py): DIAG lv:vfe - the pixel path beside the RDI one */
#define VP_BUF          (8u << 20)
static uint64_t vp_pa;
static vm_offset_t vp_va;
static uint32_t vp_w, vp_h, vp_on, vp_freeze;
static volatile uint32_t vp_req;
static char vp_cmd[512];
#define VP_NX           8192
static uint32_t vp_xo[VP_NX], vp_xv[VP_NX], vp_nx;     /* staged register writes (lv:vfe x, rp) */
static uint32_t vp_sof, vp_eof, vp_upd, vp_y, vp_c, vp_s0or, vp_s1or, vp_polls;

static const char *
vp_num(const char *s, uint32_t *v)
{
	while (*s == ' ') {
		s++;
	}
	uint32_t r = 0, base = 10;
	if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) {
		base = 16;
		s += 2;
	}
	const char *st = s;
	for (;; s++) {
		uint32_t d;
		char c = *s;
		if (c >= '0' && c <= '9') {
			d = (uint32_t)(c - '0');
		} else if (base == 16 && c >= 'a' && c <= 'f') {
			d = (uint32_t)(c - 'a' + 10);
		} else if (base == 16 && c >= 'A' && c <= 'F') {
			d = (uint32_t)(c - 'A' + 10);
		} else {
			break;
		}
		r = r * base + d;
	}
	*v = r;
	return s == st ? NULL : s;
}

static uint32_t
vp_step(uint32_t in, uint32_t out)     /* phase step: (in / out) in Q(14 + k), k in bits 31:28 */
{
	uint32_t k = in < 4 * out ? 3 : in < 8 * out ? 2 : in < 16 * out ? 1 : 0;
	return k << 28 | (uint32_t)(((uint64_t)in << (14 + k)) / out);
}

/* one output's scaler (Y, then CbCr at half size, both from the full-size input) and crop */
static void
vp_scaler(uint32_t b, uint32_t iw, uint32_t ih, uint32_t ow, uint32_t oh)
{
	for (uint32_t p = 0; p < 2; p++) {
		uint32_t w = p ? ow / 2 : ow, h = p ? oh / 2 : oh, o = b + p * 0x2c;
		wr(cr_vfe, o + 0x00, 3);
		wr(cr_vfe, o + 0x04, (w - 1) << 16 | (iw - 1));
		wr(cr_vfe, o + 0x08, vp_step(iw, w));
		wr(cr_vfe, o + 0x0c, 0);
		wr(cr_vfe, o + 0x10, 0);
		wr(cr_vfe, o + 0x14, iw);
		wr(cr_vfe, o + 0x18, (h - 1) << 16 | (ih - 1));
		wr(cr_vfe, o + 0x1c, vp_step(ih, h));
		wr(cr_vfe, o + 0x20, 0);
		wr(cr_vfe, o + 0x24, 0);
		wr(cr_vfe, o + 0x28, ih);
	}
	wr(cr_vfe, b + 0x58, ow - 1);
	wr(cr_vfe, b + 0x5c, oh - 1);
	wr(cr_vfe, b + 0x60, ow / 2 - 1);
	wr(cr_vfe, b + 0x64, oh / 2 - 1);
}

static void
vp_dmi(uint32_t bank, uint32_t n, const uint32_t *v, uint32_t v0, uint32_t step)
{
	wr(cr_vfe, 0xc24, 0x100 | bank);
	wr(cr_vfe, 0xc28, 0);
	for (uint32_t i = 0; i < n; i++) {
		wr(cr_vfe, 0xc30, v != NULL ? v[i] : v0 + i * step);
	}
	wr(cr_vfe, 0xc24, 0x100);
	wr(cr_vfe, 0xc28, 0);
}

/* write master n (image): ping = pong = pa, plane w x h bytes */
static void
vp_wm(uint32_t n, uint64_t pa, uint32_t w, uint32_t h, uint32_t ub)
{
	uint32_t b = 0xa0 + 0x2c * n, wpl = w / 8;
	wr(cr_vfe, b + 0x04, (uint32_t)pa);
	wr(cr_vfe, b + 0x08, (uint32_t)pa + w * h);
	wr(cr_vfe, b + 0x0c, (uint32_t)pa);
	wr(cr_vfe, b + 0x10, (uint32_t)pa + w * h);
	wr(cr_vfe, b + 0x14, 0);
	wr(cr_vfe, b + 0x18, ub);
	wr(cr_vfe, b + 0x1c, ((wpl + 3) / 4 - 1) << 16 | (h - 1));
	wr(cr_vfe, b + 0x20, ((wpl + 1) / 2) << 16 | (h - 1) << 2 | 3);
	wr(cr_vfe, b + 0x24, 0);                /* nothing until the first update (vp_irq): a whole frame first */
	wr(cr_vfe, b + 0x28, 0xffffffffu);
}

static void
vp_stop(void)
{
	if (!vp_on) {
		return;
	}
	wr(cr_ispif, 0x248, 0xfffffffcu);               /* PIX0 off at the frame boundary */
	wr(cr_vfe, 0x478, 0);                           /* CAMIF off at the frame boundary */
	delay(80000);                                   /* two frames: the pipeline drains */
	wr(cr_vfe, 0x478, 6);
	wr(cr_vfe, 0xcec, 1u << 4);
	wr(cr_vfe, 0xcec, 1u << 6);
	wr(cr_vfe, 0x0c4 + 0x2c * 2, 0);
	wr(cr_vfe, 0x0c4 + 0x2c * 3, 0);
	wr(cr_vfe, 0x080, 0x0c);                /* reload write masters 2 and 3 (as the stock stop does for all) */
	wr(cr_vfe, 0x4ac, 1);
	vp_on = 0;
	(void)cam_rcg(0x3600, 0x609, "vfe0");
	printf("LV VFE: pixel path off\n");
}

static void
vp_irq(uint32_t s0, uint32_t s1)
{
	if (!vp_on) {
		return;
	}
	vp_polls++;
	vp_s0or |= s0;
	vp_s1or |= s1;
	vp_sof += s0 & 1;
	vp_eof += (s0 >> 1) & 1;
	vp_upd += (s0 >> 4) & 1;
	if (vp_freeze == 4 && (s0 & (1u << 4))) {       /* the first update: writing from the next frame on */
		wr(cr_vfe, 0x0c4 + 0x2c * 2, 1);
		wr(cr_vfe, 0x0c4 + 0x2c * 3, 1);
		wr(cr_vfe, 0x4ac, 1);
		vp_freeze = 0;
	}
	vp_y += (s0 >> 10) & 1;
	vp_c += (s0 >> 11) & 1;
	if (vp_freeze == 1 && (s0 & (1u << 11))) {      /* a whole frame: keep it */
		wr(cr_vfe, 0x0c4 + 0x2c * 2, 0);
		wr(cr_vfe, 0x0c4 + 0x2c * 3, 0);
		wr(cr_vfe, 0x4ac, 1);
		vp_freeze = 2;
	} else if (vp_freeze == 2 && (s0 & 1)) {        /* the next frame started: nothing written to it */
		vp_freeze = 3;
		printf("LV VFE: the frame goes to the host (NV12 %u x %u)\n", vp_w, vp_h);
		lv_usb_shot_raw(vp_pa, vp_w, vp_h * 3 / 2, vp_w);
	}
}

static void
vp_service(void)
{
	char c[sizeof(vp_cmd)];
	memcpy(c, vp_cmd, sizeof(c));
	c[sizeof(c) - 1] = 0;
	vp_req = 0;
	const char *a = c;
	while (*a == ' ') {
		a++;
	}
	uint32_t v[8] = { 0 };
	if (strncmp(a, "on", 2) == 0) {
		const char *p = a + 2;
		v[2] = 0;
		v[3] = 0;
		v[4] = 0x1ff;
		v[5] = cam_front ? 2 : 1;               /* Bayer order: main GRBG, front BGGR */
		for (int i = 0; i < 6; i++) {
			const char *q = vp_num(p, &v[i]);
			if (q == NULL) {
				break;
			}
			p = q;
		}
		uint32_t w = v[0] & ~31u, h = v[1] & ~1u;
		if (w < 64 || h < 64 || w > cr_w || h > cr_h || w * h * 3 / 2 > VP_BUF) {
			printf("LV VFE: on: bad size %u x %u (input %u x %u)\n", w, h, cr_w, cr_h);
			return;
		}
		if (vp_pa == 0) {
			void *va = NULL;
			uint64_t pa = topaz_gpu_pool_alloc(VP_BUF, &va);
			if (pa == 0 || va == NULL || pa + VP_BUF > 0xC0000000ull) {
				printf("LV VFE: on: no pool memory below 3 GB (0x%llx)\n", pa);
				return;
			}
			vp_pa = pa;
			vp_va = (vm_offset_t)va;
		}
		memset((void *)vp_va, 0x10, w * h);
		memset((void *)(vp_va + w * h), 0x80, w * h / 2);
		sweet_dcache_flush(vp_va, w * h * 3 / 2);
		vp_w = w;
		vp_h = h;
		/* the pixel path needs more than the RDI's 120 MHz (CAMIF errors): GPLL0 / 2 = 300 MHz */
		(void)cam_rcg(0x3600, 0x603, "vfe0");
		/* the clock mux: CSID1 into VFE0's pixel interface */
		wr(cr_mux, 0x020, (rd(cr_mux, 0x020) & ~0xfu) | 1);
		/* staged configuration (lv:vfe x), written before anything streams through the modules */
		for (uint32_t i = 0; i < vp_nx; i++) {
			wr(cr_vfe, vp_xo[i], vp_xv[i]);
		}
		/* modules */
		wr(cr_vfe, 0x050, v[5] & 3);
		wr(cr_vfe, 0x040, v[2]);
		wr(cr_vfe, 0x048, v[3]);
		wr(cr_vfe, 0x04c, v[4]);
		/* the viewfinder output: colour transform identity + clamp, scaler, crop */
		static const uint32_t ct[8] = { 0x400, 0, 0x4000000, 0, 0, 0x400, 0xffffff, 0 };
		for (uint32_t i = 0; i < 8; i++) {
			wr(cr_vfe, 0x98c + 4 * i, ct[i]);
		}
		wr(cr_vfe, 0xa14, 0xffffff);
		wr(cr_vfe, 0xa18, 0);
		vp_scaler(0x9ac, cr_w, cr_h, w, h);
		/* CAMIF */
		wr(cr_vfe, 0x484, (cr_h - 1) << 16 | (cr_w - 1));
		wr(cr_vfe, 0x488, cr_w - 1);
		wr(cr_vfe, 0x48c, cr_h - 1);
		wr(cr_vfe, 0x494, 0x1f1f);
		wr(cr_vfe, 0x498, 0xffffffffu);
		wr(cr_vfe, 0x49c, 0xffffffffu);
		wr(cr_vfe, 0x4a0, 20u << 16 | (cr_h - 50));
		/* write masters 2 (Y) and 3 (CbCr) as the viewfinder pair */
		vp_wm(2, vp_pa, w, h, 0x0300017f);
		vp_wm(3, vp_pa + w * h, w, h / 2, 0x048000ff);
		wr(cr_vfe, 0x094, 0x0035u << 16 | 0x0001);
		for (uint32_t i = 0; i < vp_nx; i++) {  /* staged xbar values win (another output) */
			if (vp_xo[i] >= 0x090 && vp_xo[i] <= 0x09c) {
				wr(cr_vfe, vp_xo[i], vp_xv[i]);
			}
		}
		wr(cr_vfe, 0x05c, rd(cr_vfe, 0x05c) | 0x0c13);
		wr(cr_vfe, 0x060, 0xffffffffu);
		wr(cr_vfe, 0x03c, rd(cr_vfe, 0x03c) | 0x0c);
		wr(cr_vfe, 0xcec, 2u << 4);
		wr(cr_vfe, 0xcec, 2u << 6);
		wr(cr_vfe, 0x080, 0x0c);
		wr(cr_vfe, 0x4ac, 1);
		/* ISPIF: PIX0 from CSID1, CID 0 (the RDI's too), on at the frame boundary */
		wr(cr_ispif, 0x200, rd(cr_ispif, 0x200) | 0x40);
		wr(cr_ispif, 0x244, (rd(cr_ispif, 0x244) & ~0x3u) | 1);
		wr(cr_ispif, 0x254, 1);
		wr(cr_ispif, 0x01c, 1);
		wr(cr_ispif, 0x248, 0xfffffffdu);
		wr(cr_vfe, 0x47c, 0x40);
		wr(cr_vfe, 0x478, 4);
		wr(cr_vfe, 0x478, 1);
		vp_on = 1;
		vp_freeze = 4;
		vp_sof = vp_eof = vp_upd = vp_y = vp_c = vp_s0or = vp_s1or = vp_polls = 0;
		printf("LV VFE: pixel path on: %u x %u -> NV12 %u x %u at 0x%llx, modules 0x%x 0x%x 0x%x, %u staged\n", cr_w, cr_h, w, h,
		    vp_pa, v[2], v[3], v[4], vp_nx);
		return;
	}
	if (!vp_on) {
		printf("LV VFE: the pixel path is off (lv:vfe on W H first)\n");
		return;
	}
	if (strncmp(a, "off", 3) == 0) {
		vp_stop();
	} else if (a[0] == 'w' && a[1] == ' ') {
		const char *p = a + 1;
		uint32_t n = 0, off, val;
		for (;;) {
			const char *q = vp_num(p, &off);
			const char *r = q != NULL ? vp_num(q, &val) : NULL;
			if (r == NULL) {
				break;
			}
			p = r;
			if (off < 0x1000 && (off & 3) == 0) {
				wr(cr_vfe, off, val);
				n++;
			}
		}
		wr(cr_vfe, 0x4ac, 1);
		printf("LV VFE: %u writes\n", n);
	} else if (strncmp(a, "rd", 2) == 0) {
		uint32_t off = 0, n = 1;
		const char *q = vp_num(a + 2, &off);
		if (q != NULL) {
			(void)vp_num(q, &n);
		}
		n = n < 1 ? 1 : n > 64 ? 64 : n;
		for (uint32_t i = 0; i < n && off + 4 * i < 0x1000; i += 4) {
			printf("LV VFE: 0x%03x: %08x %08x %08x %08x\n", off + 4 * i, rd(cr_vfe, off + 4 * i), rd(cr_vfe, off + 4 * i + 4),
			    rd(cr_vfe, off + 4 * i + 8), rd(cr_vfe, off + 4 * i + 12));
		}
	} else if (strncmp(a, "dl", 2) == 0 || strncmp(a, "dt", 2) == 0) {
		bool list = a[1] == 't';
		uint32_t bank = 0, n = 0;
		const char *p = vp_num(a + 2, &bank);
		p = p != NULL ? vp_num(p, &n) : NULL;
		if (p == NULL || n == 0 || n > 512) {
			printf("LV VFE: dl/dt: BANK N ...\n");
			return;
		}
		static uint32_t t[512];
		uint32_t v0 = 0, st = 0;
		if (list) {
			uint32_t k = 0, last = 0;
			for (; k < n; k++) {
				const char *q = vp_num(p, &t[k]);
				if (q == NULL) {
					break;
				}
				last = t[k];
				p = q;
			}
			for (; k < n; k++) {
				t[k] = last;
			}
		} else {
			const char *q = vp_num(p, &v0);
			if (q != NULL) {
				(void)vp_num(q, &st);
			}
		}
		wr(cr_vfe, 0x02c, 0xffff);
		wr(cr_vfe, 0x034, 0xffff);
		vp_dmi(bank, n, list ? t : NULL, v0, st);
		wr(cr_vfe, 0x02c, 0);
		wr(cr_vfe, 0x034, 0);
		printf("LV VFE: bank 0x%x: %u words\n", bank, n);
	} else if (strncmp(a, "lin", 3) == 0) {
		/*
		 * linearization (LENS bit 1): per channel 8 knees (14-bit, two a register, 0x4e0 + 0x10 * ch) and 9 segments
		 * in DMI banks 0x109/0x10a (64-bit, 4 channels a segment): slope Q11 << 14 | base (14-bit). Out = (in - black) x gain.
		 */
		uint32_t black = 1024, g256 = 256;
		const char *q = vp_num(a + 3, &black);
		if (q != NULL) {
			(void)vp_num(q, &g256);
		}
		uint32_t span = 16383 - black, d = span / 8;
		uint32_t gq11 = (uint32_t)((uint64_t)g256 * 8 * 16383 / span);  /* 2048 = 1.0, full scale to 16383 */
		static uint32_t t[36];
		uint32_t k[8];
		for (uint32_t i = 0; i < 8; i++) {
			k[i] = black + i * d;
		}
		for (uint32_t sg = 0; sg < 9; sg++) {
			uint32_t base = sg == 0 ? 0 : (uint32_t)(((uint64_t)(k[sg - 1] - black) * gq11) >> 11);
			base = base > 16383 ? 16383 : base;
			for (uint32_t c = 0; c < 4; c++) {
				t[4 * sg + c] = sg == 0 ? 0 : (gq11 << 14 | base);
			}
		}
		wr(cr_vfe, 0x02c, 0xffff);
		for (uint32_t bank = 0x109; bank <= 0x10a; bank++) {
			wr(cr_vfe, 0xc24, 0x100 | bank);
			wr(cr_vfe, 0xc28, 0);
			for (uint32_t i = 0; i < 36; i++) {
				wr(cr_vfe, 0xc2c, 0);
				wr(cr_vfe, 0xc30, t[i]);
			}
			wr(cr_vfe, 0xc24, 0x100);
			wr(cr_vfe, 0xc28, 0);
		}
		wr(cr_vfe, 0x02c, 0);
		wr(cr_vfe, 0x4dc, 1);
		for (uint32_t c = 0; c < 4; c++) {
			for (uint32_t i = 0; i < 4; i++) {
				wr(cr_vfe, 0x4e0 + 0x10 * c + 4 * i, k[2 * i] << 16 | k[2 * i + 1]);
			}
		}
		wr(cr_vfe, 0x4ac, 1);
		printf("LV VFE: linearization: black %u, gain %u/256 (slope 0x%x)\n", black, g256, gq11);
	} else if (strncmp(a, "gam", 3) == 0) {
		uint32_t k = 0;
		(void)vp_num(a + 3, &k);
		static uint32_t g[513];
		for (uint32_t i = 0; i <= 512; i++) {
			uint32_t x = i * 16383 / 512, y = x;
			if (k == 1) {
				/* the NEON path's curve: a square root with a linear foot (x 4 below 1/64) */
				if (x < 256) {
					y = x * 4;
				} else {
					uint32_t r = 0;
					while ((r + 1) * (r + 1) <= x * 16383) {
						r++;
					}
					y = r;
				}
			}
			g[i] = y > 16383 ? 16383 : y;
		}
		static uint32_t e[512];
		for (uint32_t i = 0; i < 512; i++) {
			e[i] = (g[i + 1] - g[i]) << 14 | g[i];
		}
		wr(cr_vfe, 0x034, 0xffff);
		vp_dmi(0x11a, 512, e, 0, 0);
		vp_dmi(0x11c, 512, e, 0, 0);
		vp_dmi(0x11e, 512, e, 0, 0);
		wr(cr_vfe, 0x034, 0);
		wr(cr_vfe, 0x798, 0);
		wr(cr_vfe, 0x4ac, 1);
		printf("LV VFE: gamma %u loaded\n", k);
	} else if (strncmp(a, "st", 2) == 0) {
		printf("LV VFE: %u polls: pixel start of frame %u, end %u, update %u, Y done %u, CbCr done %u; status OR 0x%08x 0x%08x; "
		    "violation 0x%x, bus error 0x%x, ispif 0x%x\n", vp_polls, vp_sof, vp_eof, vp_upd, vp_y, vp_c, vp_s0or, vp_s1or,
		    rd(cr_vfe, 0x07c), rd(cr_vfe, 0xc94), rd(cr_ispif, 0x21c));
		vp_sof = vp_eof = vp_upd = vp_y = vp_c = vp_s0or = vp_s1or = vp_polls = 0;
	} else if (strncmp(a, "shot", 4) == 0) {
		vp_freeze = 1;
	} else if (strncmp(a, "rp", 2) == 0) {
		uint32_t from = 0, to = vp_nx;
		const char *q = vp_num(a + 2, &from);
		if (q != NULL) {
			(void)vp_num(q, &to);
		}
		to = to > vp_nx ? vp_nx : to;
		for (uint32_t i = from; i < to; i++) {
			wr(cr_vfe, vp_xo[i], vp_xv[i]);
		}
		wr(cr_vfe, 0x4ac, 1);
		printf("LV VFE: replayed %u..%u of %u\n", from, to, vp_nx);
	} else if (strncmp(a, "send", 4) == 0) {
		lv_usb_shot_raw(vp_pa, vp_w, vp_h * 3 / 2, vp_w);
	} else if (strncmp(a, "go", 2) == 0) {
		wr(cr_vfe, 0x0c4 + 0x2c * 2, 1);
		wr(cr_vfe, 0x0c4 + 0x2c * 3, 1);
		wr(cr_vfe, 0x4ac, 1);
		vp_freeze = 0;
	} else {
		printf("LV VFE: ? %s\n", a);
	}
}

void lv_vfe_cmd(const char *arg);
void
lv_vfe_cmd(const char *arg)
{
	if (!cam_live_up) {
		printf("LV VFE: the camera is not streaming\n");
		return;
	}
	if (arg[0] == 'x') {                    /* staging, here: "x" + tokens OOOVVVVVVVV (hex); "x0" empties */
		if (arg[1] == '0') {
			vp_nx = 0;
			return;
		}
		for (const char *p = arg + 1; *p != 0 && vp_nx < VP_NX;) {
			while (*p == ' ') {
				p++;
			}
			uint64_t t = 0;
			int n = 0;
			for (; n < 11; n++, p++) {
				char c = *p;
				uint32_t dd = c >= '0' && c <= '9' ? (uint32_t)(c - '0') : c >= 'a' && c <= 'f' ? (uint32_t)(c - 'a' + 10) : 99;
				if (dd == 99) {
					break;
				}
				t = t << 4 | dd;
			}
			if (n != 11) {
				break;
			}
			vp_xo[vp_nx] = (uint32_t)(t >> 32) & 0xffc;
			vp_xv[vp_nx] = (uint32_t)t;
			vp_nx++;
		}
		return;
	}
	if (vp_req) {
		printf("LV VFE: the last command is still waiting\n");
		return;
	}
	strlcpy(vp_cmd, arg, sizeof(vp_cmd));
	OSMemoryBarrier();
	vp_req = 1;
}

static void
cam_live_run(void)
{''')

patch(C, '''		wr(cr_ispif, 0x01c, 1);
		ovf += (s1 >> 9) & 1;''', '''		wr(cr_ispif, 0x01c, 1);
		vp_irq(s0, s1);                 /* lavender (mk_vfediag.py) */
		if (vp_req) {
			vp_service();
		}
		ovf += (s1 >> 9) & 1;''')

patch(C, '''	cam_live_up = 0;
	lsof += sof;''', '''	vp_stop();                              /* lavender (mk_vfediag.py) */
	cam_live_up = 0;
	lsof += sof;''')

patch(U, '''	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''', '''	} else if (strncmp(cmd, "lv:vfe ", 7) == 0) {
		extern void lv_vfe_cmd(const char *arg);        /* lavender (mk_vfediag.py): DIAG, bsd/dev/sweet_cam.c */
		lv_vfe_cmd(cmd + 7);
	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''')
print("ok")
