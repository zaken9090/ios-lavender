"""lavender: JPEG on the SoC's encoder block (patch 1510) - lv_jpeg_hw.

In Photo iOS asks for a JPEG of every preview frame (Live Photo, 1504x1128, 30 a second); our NEON encoder
(1485) still costs ~12 ms of a Gold core each. The SDM660 has a JPEG encoder (0x0ca1c000, its VBIF 0x0ca60000,
SMMU stream 0x800) that takes two-plane 4:2:0 input, quantisation tables as 16-bit reciprocals in raster order,
and writes the entropy-coded data (with EOI) with the standard Huffman tables. Programming as observed on the
stock system (docs/ANDROID-CAPTURE.md, session 2): reset 0x32093 (status bit 28), core/fetch/write engine set-up,
plane sizes (H-1)<<16|(W-1), MCU counts, tables through the DMI port, prefetch windows, CMD 0x700 then 1,
frame done = status bit 0, byte count at 0x180.

lv_jpeg_hw=1 (default; 0: off): a request that fits (4:2:0 full range '420f', no crop offset, the source in the GPU pool below
3 GB, the camera streaming - its power domain and the MMSS SMMU are up then) is encoded by the block: our own
headers (SOI, JFIF, DQT, SOF0, DHT, SOS) from the NEON encoder's writer, then the block's bytes. Anything else,
a timeout or a missing EOI: the NEON encoder as before. lv_jpeg_hw=2: also decodes the block's JPEG at 1/8 and
logs the mean absolute difference of Y, Cb and Cr from the source (also with Cb/Cr exchanged). lv_jpeg_hw_fe:
the fetch engine word: 0x0a03a1f0 = the stock word 0x0a03b1f0 (CrCb input) with bit 12 clear for our CbCr; found
by flipping bits one per encode with the check (bit 0 swaps the bytes of both planes, bit 8 and some others stop
the block - and a stopped block did not come back with a reset, so after a timeout it is not used again this boot). lv_jpeg_hw_clk: the clock source word (default 0x505: GPLL0 / 3 = 200 MHz).
Clocks (jpeg0 0x35a8, jpeg_ahb 0x35b4, jpeg_axi 0x35b8) are on for one encode only; the camera's power-off
waits for an encode in flight.

usage: python mk_jpeghw.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


C = f'{tree}/bsd/dev/sweet_cam.c'
J = f'{tree}/iokit/Kernel/arm/LavenderJpeg.cpp'

# the camera's power-off waits for an encode in flight
patch(C, '''	/* everything back */
	for (unsigned i = CAM_FIRST_RESET; i < CAM_NPINS; i++) {''', '''	/* lavender (mk_jpeghw.py): an encode on the JPEG block in flight finishes first */
	for (int i = 0; i < 1000 && cj_busy; i++) {
		IOSleep(1);
	}
	/* everything back */
	for (unsigned i = CAM_FIRST_RESET; i < CAM_NPINS; i++) {''')

patch(C, '''static vm_offset_t cam_gcc_cfg, cam_gcc_vote, cam_mmcc, cam_cci;
static volatile uint32_t cam_busy;''', '''static vm_offset_t cam_gcc_cfg, cam_gcc_vote, cam_mmcc, cam_cci;
static volatile uint32_t cam_busy;
static volatile uint32_t cj_busy;        /* lavender (mk_jpeghw.py): an encode on the JPEG block */''')

patch(C, '''/* lavender (mk_cpucam.py): the camera's frames are coming (LavenderMetrics.cpp's Gold governor) */''', r'''/*
 * lavender (mk_jpeghw.py): the JPEG encoder block. One encode at a time (LavenderJpeg.cpp holds its lock).
 * y/c: physical plane addresses (the Venus bank's 1:1 part, below 3 GB), ylen/clen their bytes; q: 128 16-bit
 * reciprocals, luma then chroma, raster order. On success *out/*n: the entropy-coded bytes with EOI.
 */
#define CJ_PA           0x0ca1c000u
#define CJ_VBIF_PA      0x0ca60000u
#define CJ_OUT          (8u << 20)
static vm_offset_t cj_enc, cj_vbif, cj_out;
static uint64_t cj_out_pa;
static bool cj_smmu_ok, cj_rcg_ok;

static bool
cj_smmu(void)
{
	if (cj_smmu_ok) {
		return true;
	}
	if (cr_smmu == 0 || (rd(cam_mmcc, 0xe020) & 0x80000000u) == 0) {
		return false;
	}
	uint32_t nsmr = smmu_rd(0x20) & 0xff, cb = ~0u;
	for (uint32_t i = 0; i < nsmr && i < 128; i++) {
		uint32_t smr = smmu_rd(0x800 + 4 * i);
		if (smr_hit(smr, 0x800)) {
			cj_smmu_ok = true;
			return true;
		}
		if (smr_hit(smr, 0x400)) {
			cb = smmu_rd(0xc00 + 4 * i);
		}
	}
	if (cb == ~0u || ((cb >> 16) & 3) != 0) {
		printf("LV JPEG: hw: no Venus context bank (S2CR 0x%08x)\n", cb);
		return false;
	}
	for (uint32_t i = 1; i < nsmr && i < 128; i++) {
		if ((smmu_rd(0x800 + 4 * i) >> 31) == 0) {
			uint32_t val = (1u << 31) | 0x800u;
			smmu_wr(0xc00 + 4 * i, cb & 0xff);
			smmu_wr(0x800 + 4 * i, val);
			uint32_t back = smmu_rd(0x800 + 4 * i);
			printf("LV JPEG: hw: SMR%u = 0x%08x (wrote 0x%08x) -> CB%u\n", i, back, val, cb & 0xff);
			cj_smmu_ok = back == val;
			return cj_smmu_ok;
		}
	}
	printf("LV JPEG: hw: no free SMR\n");
	return false;
}

static bool
cj_clk(bool on)
{
	static const uint32_t br[3] = { 0x35b4, 0x35b8, 0x35a8 };      /* jpeg_ahb, jpeg_axi, jpeg0 */
	bool ok = true;
	if (on) {
		for (unsigned i = 0; i < 3 && ok; i++) {
			ok = cam_branch(br[i], true, "jpeg");
		}
	}
	if (!on || !ok) {
		for (unsigned i = 3; i-- > 0;) {
			(void)cam_branch(br[i], false, "jpeg");
		}
	}
	return ok;
}

int lv_jpeg_hw_encode(uint64_t y, uint64_t c, uint32_t ybpr, uint32_t cbpr, uint32_t ylen, uint32_t clen, uint32_t w,
    uint32_t h, const uint16_t *q, const uint8_t **out, uint32_t *n, uint32_t *us);
int
lv_jpeg_hw_encode(uint64_t y, uint64_t c, uint32_t ybpr, uint32_t cbpr, uint32_t ylen, uint32_t clen, uint32_t w,
    uint32_t h, const uint16_t *q, const uint8_t **out, uint32_t *n, uint32_t *us)
{
	if (w < 16 || h < 16 || w > 8192 || h > 8192 || y + ylen > 0xC0000000ull || c + clen > 0xC0000000ull || cam_mmcc == 0) {
		return -1;
	}
	cj_busy = 1;
	OSMemoryBarrier();
	if (!(cam_live_on && cam_live_up) || (rd(cam_mmcc, CAMSS_GDSC) & 0x80000000u) == 0 || !cj_smmu()) {
		cj_busy = 0;
		return -1;
	}
	if (cj_enc == 0) {
		cj_enc = ml_io_map(CJ_PA, 0x1000);
		cj_vbif = ml_io_map(CJ_VBIF_PA, 0x1000);
	}
	if (cj_out == 0) {
		void *va = NULL;
		uint64_t pa = topaz_gpu_pool_alloc(CJ_OUT, &va);
		if (pa != 0 && va != NULL && pa + CJ_OUT <= 0xC0000000ull) {
			cj_out = (vm_offset_t)va;
			cj_out_pa = pa;
		} else {
			printf("LV JPEG: hw: no pool memory below 3 GB for the output (0x%llx)\n", pa);
		}
	}
	if (cj_enc == 0 || cj_vbif == 0 || cj_out == 0) {
		cj_busy = 0;
		return -1;
	}
	uint32_t fe = 0x0a03a1f0, clk = 0x505;
	(void)PE_parse_boot_argn("lv_jpeg_hw_fe", &fe, sizeof(fe));
	(void)PE_parse_boot_argn("lv_jpeg_hw_clk", &clk, sizeof(clk));
	if (!cj_rcg_ok) {
		cj_rcg_ok = cam_rcg(0x3500, clk, "jpeg0");
		if (!cj_rcg_ok) {
			cj_busy = 0;
			return -1;
		}
	}
	uint64_t t0 = mach_absolute_time();
	if (!cj_clk(true)) {
		cj_busy = 0;
		return -1;
	}
	vm_offset_t e = cj_enc;
	int r = 0;
	wr(cj_vbif, 0x004, 1);
	wr(e, 0x018, 0);
	wr(e, 0x01c, 0xffffffffu);
	wr(e, 0x018, 0xffffffffu);
	wr(e, 0x008, 0x00032093);
	int i;
	for (i = 0; i < 2000 && !(rd(e, 0x020) & (1u << 28)); i++) {
		delay(5);
	}
	if (i == 2000) {
		printf("LV JPEG: hw: no reset (status 0x%08x, version 0x%08x)\n", rd(e, 0x020), rd(e, 0x000));
		r = -2;
		goto out;
	}
	wr(e, 0x01c, 0xffffffffu);
	{
		uint32_t cols = (w + 15) / 16, rows = (h + 15) / 16, ch = (h + 1) / 2;
		wr(e, 0x00c, 0x010a005b);
		wr(e, 0x024, fe);
		wr(e, 0x060, ((h - 1) << 16) | (w - 1));
		wr(e, 0x064, ybpr);
		wr(e, 0x068, ((ch - 1) << 16) | (w - 1));
		wr(e, 0x06c, cbpr);
		wr(e, 0x070, ((ch - 1) << 16) | (w - 1));
		wr(e, 0x08c, cbpr);
		for (uint32_t o = 0x074; o <= 0x080; o += 4) {
			wr(e, o, 0);
		}
		wr(e, 0x0c0, 0x150110f0);
		wr(e, 0x0c4, 0x24);
		wr(e, 0x0e8, CJ_OUT);
		wr(e, 0x0f4, CJ_OUT >> 12);
		wr(e, 0x100, 0);
		wr(e, 0x10c, 0);
		wr(e, 0x118, CJ_OUT >> 12);
		wr(e, 0x124, 0x1000);
		wr(e, 0x130, 0);
		wr(e, 0x13c, 0x83);
		wr(e, 0x140, ((rows - 1) << 16) | (cols - 1));
		wr(e, 0x2e8, rows - 1);
		for (uint32_t o = 0x144; o <= 0x17c; o += 4) {
			wr(e, o, 0);
		}
		for (uint32_t o = 0x27c; o <= 0x284; o += 4) {
			wr(e, o, 0x200000);
			wr(e, o + 0x10, 0x200000);
		}
		wr(e, 0x29c, 0);
		wr(e, 0x298, 0x11);
		for (unsigned k = 0; k < 128; k++) {
			wr(e, 0x2a0, q[k]);
		}
		wr(e, 0x298, 0);
		wr(e, 0x30c, 0x1111);
		wr(e, 0x318, 0x31);
		wr(e, 0x324, 0x31);
		wr(e, 0x330, 0x31);
		wr(e, 0x33c, 0);
		wr(e, 0x018, 0xffffffffu);
		wr(e, 0x010, 0x700);
		wr(e, 0x03c, 0);
		wr(e, 0x038, (uint32_t)y);
		wr(e, 0x048, 0);
		wr(e, 0x044, (uint32_t)c);
		wr(e, 0x054, 0);
		wr(e, 0x050, 0);
		wr(e, 0x310, (uint32_t)y);
		wr(e, 0x314, (uint32_t)(y + ylen - 1));
		wr(e, 0x31c, (uint32_t)c);
		wr(e, 0x320, (uint32_t)(c + clen - 1));
		wr(e, 0x328, 0);
		wr(e, 0x32c, 0);
		wr(e, 0x0cc, (uint32_t)cj_out_pa);
		wr(e, 0x0d0, 0);
		wr(e, 0x0d4, 0);
		wr(e, 0x334, (uint32_t)cj_out_pa);
		wr(e, 0x338, (uint32_t)(cj_out_pa + CJ_OUT - 1));
		wr(e, 0x018, 0x3fffffffu);
		OSMemoryBarrier();
		wr(e, 0x010, 1);
	}
	for (i = 0; i < 300 && !(rd(e, 0x020) & 1u); i++) {
		IOSleep(1);
	}
	if (!(rd(e, 0x020) & 1u)) {
		printf("LV JPEG: hw: no frame done in 300 ms (status 0x%08x)\n", rd(e, 0x020));
		wr(e, 0x018, 0);
		wr(e, 0x008, 0x00032093);
		delay(100);
		r = -3;
		goto out;
	}
	*n = rd(e, 0x180) & 0x1fffffffu;
	wr(e, 0x01c, 0xffffffffu);
	*out = (const uint8_t *)cj_out;
	if (*n < 2 || *n > CJ_OUT) {
		r = -4;
	}
out:
	wr(e, 0x018, 0);
	(void)cj_clk(false);
	OSMemoryBarrier();
	cj_busy = 0;
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	*us = (uint32_t)(ns / 1000);
	return r;
}

/* lavender (mk_cpucam.py): the camera's frames are coming (LavenderMetrics.cpp's Gold governor) */''')

# ---- LavenderJpeg.cpp: try the block first
patch(J, '''extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */''',
      '''extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */
extern "C" int lv_jpeg_hw_encode(uint64_t y, uint64_t c, uint32_t ybpr, uint32_t cbpr, uint32_t ylen, uint32_t clen,
    uint32_t w, uint32_t h, const uint16_t *q, const uint8_t **out, uint32_t *n, uint32_t *us);     /* sweet_cam.c */''')

patch(J, '''static IOReturn
lvj_request(const uint8_t *rq, uint32_t *len, const char *who, uint32_t n)
{''', '''/*
 * lavender (mk_jpeghw.py): the request on the SoC's JPEG block (sweet_cam.c), our headers in front of its bytes.
 * false: not taken (the NEON encoder does it).
 */
static uint32_t s_jpeg_hw = 1;          /* lv_jpeg_hw: 0 off, 1 on (default), 2 on + a check of each result */
static uint32_t s_jhw_ok, s_jhw_fail;
static struct lvj_dec s_jhw_dec;        /* (under s_jpeg_lock) */

static void
lvj_hw_check(const struct lvj_out *o, const struct lvj_src *src, uint32_t w, uint32_t h, uint32_t n)
{
	w &= ~1u;
	h &= ~1u;
	uint32_t ysz = w * h, csz = w * (h / 2);
	uint8_t *buf = (uint8_t *)IOMalloc(ysz + csz);
	if (buf == NULL) {
		return;
	}
	struct lvj_dst d = { buf, buf + ysz, w, w, 2, 2, 0, 0, w, h, 0, 0, w, h, 0 };
	int r = lvj_decode(&s_jhw_dec, o->p, o->n, &d, 0);
	uint64_t ey = 0, ecb = 0, ecr = 0, xcb = 0, xcr = 0;
	for (uint32_t yy = 0; yy < h; yy++) {
		const uint8_t *s0 = src->y + (uint64_t)yy * src->ybpr, *d0 = buf + (uint64_t)yy * w;
		for (uint32_t xx = 0; xx < w; xx++) {
			int dv = (int)s0[xx] - (int)d0[xx];
			ey += (uint32_t)(dv < 0 ? -dv : dv);
		}
	}
	for (uint32_t yy = 0; yy < h / 2; yy++) {
		const uint8_t *s0 = src->c + (uint64_t)yy * src->cbpr, *d0 = buf + ysz + (uint64_t)yy * w;
		for (uint32_t xx = 0; xx < w; xx += 2) {
			int a0 = (int)s0[xx] - (int)d0[xx], a1 = (int)s0[xx + 1] - (int)d0[xx + 1];
			int b0 = (int)s0[xx] - (int)d0[xx + 1], b1 = (int)s0[xx + 1] - (int)d0[xx];
			ecb += (uint32_t)(a0 < 0 ? -a0 : a0);
			ecr += (uint32_t)(a1 < 0 ? -a1 : a1);
			xcb += (uint32_t)(b0 < 0 ? -b0 : b0);
			xcr += (uint32_t)(b1 < 0 ? -b1 : b1);
		}
	}
	uint64_t nc = (uint64_t)(w / 2) * (h / 2);
	LOG("hw check %u: decode %d, mean |diff| x100: Y %llu Cb %llu Cr %llu (exchanged Cb %llu Cr %llu)", n, r,
	    ey * 100 / ysz, ecb * 100 / nc, ecr * 100 / nc, xcb * 100 / nc, xcr * 100 / nc);
	IOFree(buf, ysz + csz);
}

static bool
lvj_hw(struct lvj_out *o, const SweetSurface *s, const struct lvj_src *src, uint32_t w, uint32_t h, const uint8_t *ql,
    const uint8_t *qc, uint32_t n)
{
	uint16_t q[128];
	for (int k = 0; k < 64; k++) {
		q[k] = (uint16_t)(ql[k] <= 1 ? 0xffff : (65536 + ql[k] / 2) / ql[k]);
		q[64 + k] = (uint16_t)(qc[k] <= 1 ? 0xffff : (65536 + qc[k] / 2) / qc[k]);
	}
	uint32_t yoff = s->planes[0].offset, coff = s->planes[1].offset;
	uint32_t ylen = coff > yoff ? coff - yoff : src->ybpr * h, clen = s->allocSize > coff ? s->allocSize - coff : 0;
	const uint8_t *hb = NULL;
	uint32_t hn = 0, us = 0;
	int r = lv_jpeg_hw_encode(s->scanoutPhys + yoff, s->scanoutPhys + coff, src->ybpr, src->cbpr, ylen, clen, w, h, q,
	    &hb, &hn, &us);
	if (r == 0 && (hb[hn - 2] != 0xff || hb[hn - 1] != 0xd9)) {
		r = -5;
	}
	if (r == 0) {
		sweet_dcache_flush((vm_offset_t)hb, hn);        /* (the block wrote it) */
	}
	if (r == -3) {
		s_jpeg_hw = 0;                          /* a stopped block stays stopped: not again this boot */
	}
	if (r != 0) {
		if (r != -1 && s_jhw_fail++ < 10) {
			LOG("hw encode %u: error %d in %u us: the NEON encoder", n, r, us);
		}
		return false;
	}
	lvj_encode(o, src, 0, 0, w, h, 0, ql, qc, 0, 0, LVJ_HEAD);
	if (o->over || o->n + hn > o->cap) {
		o->over = 1;
		return true;                            /* (the caller grows the destination) */
	}
	memcpy(o->p + o->n, hb, hn);
	o->n += hn;
	if (s_jhw_ok++ < s_jpeg_log) {
		LOG("hw encode %u: %ux%u, %u + %u bytes in %u us", n, w, h, o->n - hn, hn, us);
	}
	if (s_jpeg_hw == 2) {
		lvj_hw_check(o, src, w, h, n);
	}
	return true;
}

static IOReturn
lvj_request(const uint8_t *rq, uint32_t *len, const char *who, uint32_t n)
{''')

patch(J, '''			/* (mk_jpegpar.py) in strips on several cores when there are workers and rows enough; else on one */
			if (s_jpar_threads == 0 ||''', '''			/* (mk_jpeghw.py) the SoC's JPEG block first, when the request fits it */
			bool hw = s_jpeg_hw != 0 && sub == 0 && cx == 0 && cy == 0 && !src.video && src.csy == 2 && w <= src.w &&
			    h <= src.h && s->gpuPool && s->scanoutPhys != 0 && lvj_hw(&o, s, &src, w, h, ql, qc, n);
			/* (mk_jpegpar.py) in strips on several cores when there are workers and rows enough; else on one */
			if (hw) {
			} else if (s_jpar_threads == 0 ||''')

patch(J, '''	PE_parse_boot_argn("lv_jpeg_neon", &s_jpeg_neon, sizeof(s_jpeg_neon));''',
      '''	PE_parse_boot_argn("lv_jpeg_neon", &s_jpeg_neon, sizeof(s_jpeg_neon));
	PE_parse_boot_argn("lv_jpeg_hw", &s_jpeg_hw, sizeof(s_jpeg_hw));''')
print('ok')
