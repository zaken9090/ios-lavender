"""lavender: VIG0 fetches a compressed (UBWC) scanout surface (patch 1219).

With eagl glscan=3 (userland/gpu/patch_scandirect.py) CoreAnimation draws straight into the scanout
surfaces, compressed: the a5xx UBWC layout of userland/mesa/freedreno-a5xx-ubwc.patch, which is MDSS's
RGBA8888_UBWC (docs/UBWC-A5XX.md 1; MiCode lavender-q-oss drivers/video/fbdev/msm mdss_mdp_util.c,
mdss_mdp_pipe.c):
  meta (flags) plane at the start: stride align(ceil(align(w, 64) / 16), 64) bytes, rows align(ceil(h/4), 16),
    size rounded up to 4K                                  -> SSPP_SRC2_ADDR, SSPP_SRC_YSTRIDE1 low half
  RGB bitstream right after it: stride align(w, 64) * 4    -> SSPP_SRC0_ADDR, SSPP_SRC_YSTRIDE0 low half
  SSPP_SRC_FORMAT bit 31 (UBWC; bit 30 tile stays 0), SSPP_SRC_OP_MODE bit 0, SSPP_FETCH_CONFIG
  0x87 | highest bank bit << 18, SSPP_SRC_UNPACK_PATTERN of RGBA (the GPU's tiled BGRA holds R,G,B,A),
  SSPP_UBWC_ERROR_STATUS (0x138) bit 31 clears the error.
Such a surface carries the IOSurface value "lv-ubwc" (eagl sets it); directPresent() shows it compressed
when it is fetched whole (the scaled picture, sweetfb_fit=1, no crop offset). Every other frame goes
through scanFrom() as before, which puts VIG0 back to the linear format of the boot.

Boot-args: sweetfb_ubwc=0 - never fetch compressed (such a surface shows garbage); sweetfb_ubwc_hbb=N
(default 2: our GPU's RB/TP/UCHE bank-bit field, kernel 1187; MIUI's DT has 1 for MDSS with the GPU at 1);
sweetfb_ubwc_unpack=0xNNNNNNNN (default 0x03010002, RGBA). Log: "SWEET FB: VIG0 UBWC ..." the first
times, and any UBWC error status (the first 8).

usage: python mk_scanubwc.py XNU_TREE   (after mk_memhog.py)
"""
import sys

tree = sys.argv[1]
NL = chr(92) + 'n'


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


h = f'{tree}/iokit/Kernel/arm/SweetSurface.h'
patch(h, '''	uint32_t                  showID;       /* lavender: IOSurface value "lv-show" - the surface shown in this one's place (mk_scanout.py) */
''', '''	uint32_t                  showID;       /* lavender: IOSurface value "lv-show" - the surface shown in this one's place (mk_scanout.py) */
	bool                      ubwc;         /* lavender: IOSurface value "lv-ubwc" - its memory is UBWC-compressed RGBA8888 (mk_scanubwc.py) */
''')
patch(h, '''drawn = 0; showID = 0;''', '''drawn = 0; showID = 0; ubwc = false;''')

patch(f'{tree}/iokit/Kernel/arm/SweetSurface.cpp', '''			if (key->isEqualTo("lv-show")) {                /* lavender: mk_scanout.py */
				OSNumber *show = OSDynamicCast(OSNumber, array->getObject(0));
				s->showID = show != NULL ? show->unsigned32BitValue() : 0;
			}''', '''			if (key->isEqualTo("lv-show")) {                /* lavender: mk_scanout.py */
				OSNumber *show = OSDynamicCast(OSNumber, array->getObject(0));
				s->showID = show != NULL ? show->unsigned32BitValue() : 0;
			}
			if (key->isEqualTo("lv-ubwc")) {                /* lavender: mk_scanubwc.py */
				OSNumber *u = OSDynamicCast(OSNumber, array->getObject(0));
				s->ubwc = u != NULL && u->unsigned32BitValue() != 0;
			}''')

fb = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
patch(fb, '''	void          scanFrom(uint64_t pa, uint32_t stride);
''', '''	void          scanFrom(uint64_t pa, uint32_t stride);
	bool          scanFromUbwc(uint64_t base, uint32_t width, uint32_t height, uint64_t size);  /* lavender: mk_scanubwc.py */
''')

patch(fb, '''void
AppleCLCD::scanFrom(uint64_t pa, uint32_t stride)
{
	if (fVig0 == NULL || fCtl0 == NULL) {
		return;         /* lavender: no MDP access */
	}''', '''/*
 * lavender (mk_scanubwc.py): VIG0's format registers as the boot left them (linear), saved the first
 * time a compressed frame is shown, and whether VIG0 fetches compressed now.
 */
static bool lv_vig0_ubwc, lv_vig0_saved;
static uint32_t lv_vig0_format, lv_vig0_unpack, lv_vig0_opmode, lv_vig0_fetch, lv_vig0_stride1;

static void
lv_vig0_linear(volatile uint32_t *vig0)
{
	if (!lv_vig0_ubwc) {
		return;
	}
	vig0[0x30 / 4] = lv_vig0_format;        /* SSPP_SRC_FORMAT */
	vig0[0x34 / 4] = lv_vig0_unpack;        /* SSPP_SRC_UNPACK_PATTERN */
	vig0[0x38 / 4] = lv_vig0_opmode;        /* SSPP_SRC_OP_MODE */
	vig0[0x48 / 4] = lv_vig0_fetch;         /* SSPP_FETCH_CONFIG */
	vig0[0x28 / 4] = lv_vig0_stride1;       /* SSPP_SRC_YSTRIDE1 */
	vig0[0x1c / 4] = 0;                     /* SSPP_SRC2_ADDR */
	lv_vig0_ubwc = false;
}

/*
 * A compressed RGBA8888 frame of width x height at `base` (meta plane first, MDSS RGBA8888_UBWC),
 * fetched whole; false: it cannot be (VIG0 left as it was).
 */
bool
AppleCLCD::scanFromUbwc(uint64_t base, uint32_t width, uint32_t height, uint64_t size)
{
	static int on = -1, hbb = 2;
	static uint32_t unpack = 0x03010002;    /* RGBA: C2 (R), C0 (G), C1 (B), C3 (A) */
	static uint32_t told, errors;

	if (on < 0) {
		on = 1;
		PE_parse_boot_argn("sweetfb_ubwc", &on, sizeof(on));
		PE_parse_boot_argn("sweetfb_ubwc_hbb", &hbb, sizeof(hbb));
		PE_parse_boot_argn("sweetfb_ubwc_unpack", &unpack, sizeof(unpack));
	}
	if (fVig0 == NULL || fCtl0 == NULL || on == 0) {
		return false;
	}
	uint32_t aw = (width + 63) & ~63u;
	uint32_t meta_stride = (((aw + 15) / 16) + 63) & ~63u;
	uint32_t meta_size = (meta_stride * ((((height + 3) / 4) + 15) & ~15u) + 4095) & ~4095u;
	uint32_t stride0 = aw * 4;
	uint64_t need = (uint64_t)meta_size + (uint64_t)stride0 * ((height + 15) & ~15u);
	if ((base & 0xfff) != 0 || need > size || base + need >= (1ull << 32)) {
		if (told++ < 3) {
			IOLog("SWEET FB: VIG0 UBWC: %ux%u at %#llx (%llu of %llu bytes) cannot be fetched\\n", width, height, base, need, size);
		}
		return false;
	}
	if (!lv_vig0_saved) {
		lv_vig0_format = fVig0[0x30 / 4];
		lv_vig0_unpack = fVig0[0x34 / 4];
		lv_vig0_opmode = fVig0[0x38 / 4];
		lv_vig0_fetch = fVig0[0x48 / 4];
		lv_vig0_stride1 = fVig0[0x28 / 4];
		lv_vig0_saved = true;
	}
	scaleSet(fScaleWant);
	fScaleWant = false;
	uint32_t err = fVig0[0x138 / 4];
	if ((err & 0x7fffffffu) != 0 && errors++ < 8) {
		IOLog("SWEET FB: VIG0 UBWC error status %#x (frame before this one)\\n", err);
	}
	fVig0[0x30 / 4] = (lv_vig0_format & ~(3u << 30)) | (1u << 31);       /* UBWC fetch */
	fVig0[0x34 / 4] = unpack;
	fVig0[0x38 / 4] = lv_vig0_opmode | 1u;                                  /* BWC_EN */
	fVig0[0x48 / 4] = 0x87u | ((uint32_t)hbb << 18);
	fVig0[0x14 / 4] = (uint32_t)(base + meta_size);                         /* SRC0: the RGB bitstream */
	fVig0[0x18 / 4] = 0;
	fVig0[0x1c / 4] = (uint32_t)base;                                       /* SRC2: the meta plane */
	fVig0[0x20 / 4] = 0;
	fVig0[0x24 / 4] = stride0;                                              /* YSTRIDE0: plane 0 | plane 1 << 16 */
	fVig0[0x28 / 4] = meta_stride;                                          /* YSTRIDE1: plane 2 | plane 3 << 16 */
	fVig0[0x138 / 4] = 1u << 31;                                            /* clear the UBWC error */
	__asm__ volatile("dsb sy" ::: "memory");
	fCtl0[0x18 / 4] = 0x20001;      /* flush VIG0 + CTL: latched at the next vsync */
	__asm__ volatile("dsb sy" ::: "memory");
	if (!lv_vig0_ubwc && told++ < 3) {
		IOLog("SWEET FB: VIG0 UBWC %ux%u: meta %#llx (stride %u, %u bytes), RGB %#llx (stride %u), fetch %#x, unpack %#x, format %#x (boot %#x)\\n",
		    width, height, base, meta_stride, meta_size, base + meta_size, stride0, fVig0[0x48 / 4], unpack, fVig0[0x30 / 4], lv_vig0_format);
	}
	lv_vig0_ubwc = true;
	fScanPhys = base + meta_size;
	fScanStride = stride0;
	return true;
}

void
AppleCLCD::scanFrom(uint64_t pa, uint32_t stride)
{
	if (fVig0 == NULL || fCtl0 == NULL) {
		return;         /* lavender: no MDP access */
	}
	lv_vig0_linear(fVig0);                  /* lavender: mk_scanubwc.py */''')

patch(fb, '''				} else if (s->gpuPool) {
					/* GPU pool memory (write-combined): the MDP scans the surface itself, no copy */
					fScaleWant = scaled;
					scanFrom(pa, s->bytesPerRow);''', '''				} else if (s->gpuPool) {
					/* GPU pool memory (write-combined): the MDP scans the surface itself, no copy */
					fScaleWant = scaled;
					/* lavender (mk_scanubwc.py): a compressed surface, fetched whole */
					if (!(s->ubwc && ox == 0 && oy == 0 &&
					    scanFromUbwc(s->scanoutPhys + s->offset, s->width, s->height, s->allocSize - s->offset))) {
						fScaleWant = scaled;
						scanFrom(pa, s->bytesPerRow);
					}''')
print('ok')
