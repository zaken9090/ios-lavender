r"""lavender: cameras, stage 2b - one raw frame of the main sensor in memory (patch 1392).

lv:camraw (mk_camraw1.py) now also brings up the receive path before it starts the sensor, as Linux's camss
driver does for SDM660 (drivers/media/platform/qcom/camss: csiphy-3ph-1-0, csid-4-7, ispif, vfe-4-8):
  CSIPHY1 (0x0c825000, D-PHY, 4 data lanes at 0x000/0x200/0x400/0x600 + clock lane 0x700, settle 0x14)
  -> CSID1 (0x0ca30400: RAW10, data type 0x2b, VC 0 -> CID 0, RDI)
  -> ISPIF (0x0ca31000: CSID1 into VFE0's RDI0, frame boundary on)
  -> VFE0 (0x0ca10000: RDI0 -> write master 0, frame based, one frame in 32 written, ping = pong).
Clocks from GPLL0 (csi1, csi1 PHY timer, csiphy 200 MHz; vfe0 120 MHz), VFE0 power domain, the VBIF values
of the stock device tree. The VFE masters (MMSS SMMU streams 0xc00-0xc03) get one stream entry (mask 3) on
the context bank the Venus streams use (identity, set up by LavenderVenus at boot); without it the camera
path is not started. The buffer: 4 MiB of the kernel pool (Normal NC, contiguous, below 3 GiB), filled with 0xA5 first.

Then the sensor streams for 2 s while the kernel polls the status registers (CSIPHY status, CSID / ISPIF /
VFE interrupt status, latched but not routed): "LV CAM: rdi: ..." lines count start-of-frames, frames
written, overflows and violations. After the stop the buffer is checked (bytes changed from 0xA5) and, when
a frame came, sent to the host like a screenshot ("@@LVSHOT 2000 1500 2504 ...@@", RAW10 MIPI packed,
2504 bytes a line). tools/steps.py: step `camraw NAME [MODE]` saves it as dump/cam_TAG_NAME.raw.
lv_cam_rdi=0 skips the receive path (the sensor alone, as 1391).

usage: python mk_camraw2.py XNU_TREE   (after mk_camraw1.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


# the frame goes out through the screenshot path
patch(f'{tree}/bsd/dev/sweet_usb.c', [
    (r'''volatile int sweet_shot_busy;
''', r'''volatile int sweet_shot_busy;

/* lavender (mk_camraw2.py): lv:camraw's frame out like a screenshot - physical, contiguous */
static volatile uint64_t ud_raw_pa;
static uint32_t ud_raw_w, ud_raw_h, ud_raw_s;
void lv_usb_shot_raw(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);
void
lv_usb_shot_raw(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride)
{
	ud_raw_w = w;
	ud_raw_h = h;
	ud_raw_s = stride;
	ud_raw_pa = pa;
	ud.shot_pending = true;
}
'''),
    (r'''		ud.shot_pending = false;
		if (SecureDTLookupEntry(NULL, "/sweet-fbcon", &node) != kSuccess ||''', r'''		ud.shot_pending = false;
		if (ud_raw_pa != 0) {
			ud.shot_pa = ud_raw_pa;
			ud_raw_pa = 0;
			ud.shot_left = (uint64_t)ud_raw_s * ud_raw_h;
			uint32_t rn = (uint32_t)snprintf((char *)(ud.dma + UD_TX), UD_BUF_MAX, "\n@@LVSHOT %u %u %u %llu@@\n",
			    ud_raw_w, ud_raw_h, ud_raw_s, ud.shot_left);
			ud.tx_busy = true;
			ud_start_trb(EP_TX, UD_TRB_TX, UD_TX, rn, TRBCTL_NORMAL);
			return true;
		}
		if (SecureDTLookupEntry(NULL, "/sweet-fbcon", &node) != kSuccess ||'''),
])

patch(f'{tree}/bsd/dev/sweet_cam.c', [
    (r'''#include <kern/kalloc.h>
''', r'''#include <kern/kalloc.h>
extern void *topaz_pool_alloc(uint64_t size, uint64_t *pa);
extern void lv_usb_shot_raw(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);
'''),
    (r'''static void
cam_raw_run(void)
{''', r'''/* ---------------- the receive path (mk_camraw2.py) */
#define CSIPHY1_PA      0x0c825000u
#define CSID_PA         0x0ca30000u     /* CSID1 at +0x400 */
#define ISPIF_PA        0x0ca31000u
#define CAMCLKMUX_PA    0x0ca00000u     /* ISPIF RDI mux +0x28 */
#define VFE0_PA         0x0ca10000u
#define VBIF_PA         0x0ca40000u
#define MSMMU_PA        0x0cd00000u
#define RDI_W           2000u
#define RDI_H           1500u
#define RDI_STRIDE      2504u           /* 2000 px RAW10 = 2500 bytes, 8-byte lines */
#define RDI_BUF         (4u << 20)

static vm_offset_t cr_phy, cr_csid, cr_ispif, cr_mux, cr_vfe, cr_vbif, cr_smmu, cr_buf;
static uint64_t cr_buf_pa;
static unsigned cam_rdi = 1;
static uint32_t cr_gcc_vote_was;

static uint32_t
smmu_rd(uint32_t off)                   /* one plain ldr (the hypervisor emulates the SMMU) */
{
	uint32_t v;
	volatile uint8_t *a = (volatile uint8_t *)(cr_smmu + off);
	__asm__ volatile ("dsb sy\n\tldr %w0, [%1]" : "=r"(v) : "r"(a) : "memory");
	return v;
}

static void
smmu_wr(uint32_t off, uint32_t v)
{
	volatile uint8_t *a = (volatile uint8_t *)(cr_smmu + off);
	__asm__ volatile ("dsb sy\n\tstr %w0, [%1]\n\tdsb sy" :: "r"(v), "r"(a) : "memory");
}

static bool
smr_hit(uint32_t smr, uint32_t sid)
{
	return (smr >> 31) != 0 && ((smr ^ sid) & ~((smr >> 16) & 0x7fff) & 0x7fff) == 0;
}

/* the VFE streams 0xc00-0xc03 onto the Venus streams' context bank */
static bool
cam_smmu(void)
{
	if ((rd(cam_mmcc, 0xe020) & 0x80000000u) == 0) {
		printf("LV CAM: rdi: the MMSS SMMU is not powered (gdsc 0x%08x)\n", rd(cam_mmcc, 0xe020));
		return false;
	}
	uint32_t nsmr = smmu_rd(0x20) & 0xff, cb = ~0u, free_slot = ~0u;
	for (uint32_t i = 0; i < nsmr && i < 128; i++) {
		uint32_t smr = smmu_rd(0x800 + 4 * i);
		if (smr_hit(smr, 0xc00)) {
			printf("LV CAM: rdi: SMR%u 0x%08x passes the VFE already (S2CR 0x%08x)\n", i, smr, smmu_rd(0xc00 + 4 * i));
			return true;
		}
		if (smr_hit(smr, 0x400)) {
			cb = smmu_rd(0xc00 + 4 * i);
		}
		if ((smr >> 31) == 0 && free_slot == ~0u && i != 0) {
			free_slot = i;
		}
	}
	if (cb == ~0u || ((cb >> 16) & 3) != 0 || free_slot == ~0u) {
		printf("LV CAM: rdi: no Venus context bank (S2CR 0x%08x) or no free SMR: camera path not started\n", cb);
		return false;
	}
	/*
	 * cr1212a: one SMR with mask 3 read back 0 (the hypervisor did not take it) and the VFE's first write
	 * reset the phone. lv_cam_smr=1 (default): one SMR a stream, no mask; 2: the masked one. Each is read back;
	 * when one did not take, the path is not started.
	 */
	uint32_t how = 1;
	(void)PE_parse_boot_argn("lv_cam_smr", &how, sizeof(how));
	for (uint32_t sid = 0xc00; sid < (how == 2 ? 0xc01u : 0xc04u); sid++) {
		uint32_t val = (1u << 31) | (how == 2 ? (3u << 16) : 0) | sid, slot = ~0u;
		for (uint32_t i = 1; i < nsmr && i < 128 && slot == ~0u; i++) {
			if ((smmu_rd(0x800 + 4 * i) >> 31) == 0) {
				slot = i;
			}
		}
		if (slot == ~0u) {
			printf("LV CAM: rdi: no free SMR for stream 0x%x\n", sid);
			return false;
		}
		smmu_wr(0xc00 + 4 * slot, cb & 0xff);           /* translate, that bank */
		smmu_wr(0x800 + 4 * slot, val);
		uint32_t back = smmu_rd(0x800 + 4 * slot), s2cr = smmu_rd(0xc00 + 4 * slot);
		printf("LV CAM: rdi: SMR%u = 0x%08x (wrote 0x%08x), S2CR 0x%08x -> CB%u\n", slot, back, val, s2cr, cb & 0xff);
		if (back != val) {
			printf("LV CAM: rdi: the stream entry did not take: camera path not started\n");
			return false;
		}
	}
	(void)free_slot;
	return true;
}

static const struct {
	uint32_t off;
	const char *name;
} cr_branches[] = {
	{ 0x3224, "ispif_ahb" }, { 0x374c, "csiphy_ahb2crif" }, { 0x3054, "csi1phytimer" }, { 0x3744, "csiphy1" },
	{ 0x3734, "cphy_csid1" }, { 0x3128, "csi1_ahb" }, { 0x3124, "csi1" }, { 0x3154, "csi1pix" }, { 0x3144, "csi1rdi" },
	{ 0x3c3c, "throttle_axi" }, { 0x36b8, "vfe_vbif_ahb" }, { 0x36bc, "vfe_vbif_axi" }, { 0x3668, "vfe0_ahb" },
	{ 0x36a8, "vfe0" }, { 0x3704, "csi_vfe0" }, { 0x3720, "vfe0_stream" },
};
#define CR_NBR  (sizeof(cr_branches) / sizeof(cr_branches[0]))

static bool
cam_irq_wait(vm_offset_t b, uint32_t st, uint32_t bit, int ms)
{
	for (int i = 0; i < ms * 10; i++) {
		if (rd(b, st) & bit) {
			return true;
		}
		delay(100);
	}
	return false;
}

static void
cam_rdi_clk_off(void)
{
	for (unsigned i = CR_NBR; i-- > 0;) {
		(void)cam_branch(cr_branches[i].off, false, cr_branches[i].name);
	}
	wr(cam_mmcc, 0x3664, rd(cam_mmcc, 0x3664) | 1);         /* VFE0 power domain off */
	(void)cam_rcg(0x3600, 0, "vfe0");
	(void)cam_rcg(0x3100, 0, "csi1");
	(void)cam_rcg(0x3030, 0, "csi1phytimer");
	(void)cam_rcg(0x3800, 0, "csiphy");
	wr(cam_gcc_vote, 0x00c, (rd(cam_gcc_vote, 0x00c) & ~3u) | (cr_gcc_vote_was & 3));
}

static bool
cam_rdi_on(void)
{
	bool ok = true;

	if (cr_phy == 0) {
		cr_phy = ml_io_map(CSIPHY1_PA, 0x1000);
		cr_csid = ml_io_map(CSID_PA, 0x1000);
		cr_ispif = ml_io_map(ISPIF_PA, 0x1000);
		cr_mux = ml_io_map(CAMCLKMUX_PA, 0x1000);
		cr_vfe = ml_io_map(VFE0_PA, 0x1000);
		cr_vbif = ml_io_map(VBIF_PA, 0x1000);
		cr_smmu = ml_io_map(MSMMU_PA, 0x1000);
	}
	if (cr_buf == 0) {
		uint64_t pa = 0;
		void *va = topaz_pool_alloc(RDI_BUF, &pa);       /* zeroed, Normal NC, below 4 GB; kept */
		if (va != NULL && pa + RDI_BUF <= 0xC0000000ull) {
			cr_buf = (vm_offset_t)va;
			cr_buf_pa = pa;
		} else if (va != NULL) {
			printf("LV CAM: rdi: pool memory at 0x%llx, above 3 GB\n", pa);
		}
	}
	if (!cr_phy || !cr_csid || !cr_ispif || !cr_mux || !cr_vfe || !cr_vbif || !cr_smmu || !cr_buf) {
		printf("LV CAM: rdi: map or buffer failed (buffer 0x%llx)\n", cr_buf_pa);
		return false;
	}
	memset((void *)cr_buf, 0xa5, RDI_BUF);
	if (!cam_smmu()) {
		return false;
	}
	/* clocks: GPLL0 into MMSS, the sources, the power domain, the branches */
	cr_gcc_vote_was = rd(cam_gcc_vote, 0x00c);
	wr(cam_gcc_vote, 0x00c, cr_gcc_vote_was | 3);
	delay(10);
	ok = cam_rcg(0x3100, 0x505, "csi1") && cam_rcg(0x3030, 0x505, "csi1phytimer") && cam_rcg(0x3800, 0x505, "csiphy") &&
	    cam_rcg(0x3600, 0x609, "vfe0");
	wr(cam_mmcc, 0x3664, rd(cam_mmcc, 0x3664) & ~1u);
	for (int i = 0; i < 500 && !(rd(cam_mmcc, 0x3664) & (1u << 31)); i++) {
		delay(100);
	}
	if (!(rd(cam_mmcc, 0x3664) & (1u << 31))) {
		printf("LV CAM: rdi: the VFE0 power domain does not come up (0x%08x)\n", rd(cam_mmcc, 0x3664));
		ok = false;
	}
	for (unsigned i = 0; ok && i < CR_NBR; i++) {
		ok = cam_branch(cr_branches[i].off, true, cr_branches[i].name);
	}
	if (!ok) {
		cam_rdi_clk_off();
		return false;
	}
	/* VBIF as the stock device tree */
	wr(cr_vbif, 0x124, 0x3);
	wr(cr_vbif, 0xac, 0x40);
	wr(cr_vbif, 0xd0, 0x1010);
	/* resets */
	wr(cr_vfe, 0x05c, 0x80000000u);
	wr(cr_vfe, 0x064, 0xffffffffu);
	wr(cr_vfe, 0x058, 1);
	wr(cr_vfe, 0x018, 0x3ff);
	bool vr = cam_irq_wait(cr_vfe, 0x06c, 1u << 31, 50);
	wr(cr_csid, 0x400 + 0x068, 1u << 11);
	wr(cr_csid, 0x400 + 0x010, 0x7fff);
	bool cr = cam_irq_wait(cr_csid, 0x400 + 0x06c, 1u << 11, 50);
	wr(cr_ispif, 0x208, rd(cr_ispif, 0x208) | (1u << 27));
	wr(cr_ispif, 0x008, 0x000f1fff);
	bool ir = cam_irq_wait(cr_ispif, 0x21c, 1u << 27, 50);
	wr(cr_phy, 0x800, 1);
	IOSleep(6);
	wr(cr_phy, 0x800, 0);
	wr(cr_phy, 0x818, 2);
	printf("LV CAM: rdi: resets: vfe %s (version 0x%08x), csid %s (0x%08x), ispif %s; csiphy %02x %02x %02x %02x\n",
	    vr ? "ok" : "NO", rd(cr_vfe, 0), cr ? "ok" : "NO", rd(cr_csid, 0x400), ir ? "ok" : "NO",
	    rd(cr_phy, 0x8e0) & 0xff, rd(cr_phy, 0x8e4) & 0xff, rd(cr_phy, 0x8e8) & 0xff, rd(cr_phy, 0x8ec) & 0xff);
	/* clear what the resets left */
	wr(cr_vfe, 0x064, rd(cr_vfe, 0x06c));
	wr(cr_vfe, 0x068, rd(cr_vfe, 0x070));
	wr(cr_vfe, 0x058, 1);
	wr(cr_csid, 0x400 + 0x064, rd(cr_csid, 0x400 + 0x06c));
	wr(cr_ispif, 0x230, rd(cr_ispif, 0x21c));
	wr(cr_ispif, 0x01c, 1);
	if (!vr || !cr) {
		cam_rdi_clk_off();
		return false;
	}

	/* VFE0: RDI0 -> write master 0 (camss-vfe-gen1.c vfe_enable_output order) */
	static const uint32_t qos[8] = { 0xaaa5aaa5, 0xaaa5aaa5, 0xaaa5aaa5, 0xaa55aaa5, 0xaa55aa55, 0xaa55aa55, 0xaa55aa55, 0x0005aa55 };
	wr(cr_vfe, 0x05c, 0x80000000u | 0x120);
	wr(cr_vfe, 0x060, (1u << 7) | (1u << 8) | (1u << 9) | (1u << 29));
	wr(cr_vfe, 0x084, 0x101);
	for (unsigned i = 0; i < 8; i++) {
		wr(cr_vfe, 0x404 + 4 * i, qos[i]);
	}
	for (unsigned i = 0; i < 16; i++) {
		wr(cr_vfe, 0x424 + 4 * i, 0xcccc1111);
	}
	wr(cr_vfe, 0x464, 0x110);
	wr(cr_vfe, 0x0b4, (rd(cr_vfe, 0x0b4) & ~0x7cu) | (31u << 2));
	wr(cr_vfe, 0x0c4, 1);                                   /* one frame of 32 */
	wr(cr_vfe, 0x4ac, rd(cr_vfe, 0x4ac) | 2);
	wr(cr_vfe, 0x0a4, (uint32_t)cr_buf_pa);
	wr(cr_vfe, 0x0ac, (uint32_t)cr_buf_pa);
	wr(cr_vfe, 0x46c, rd(cr_vfe, 0x46c) | 0x3);
	wr(cr_vfe, 0x46c, rd(cr_vfe, 0x46c) | 0x4);
	wr(cr_vfe, 0x090, rd(cr_vfe, 0x090) | (0xcu << 8));
	wr(cr_vfe, 0x0c8, 0xffffffffu);
	wr(cr_vfe, 0x46c, rd(cr_vfe, 0x46c) & ~0xf0u);
	wr(cr_vfe, 0x0b8, 0x2aa);
	wr(cr_vfe, 0x0b4, rd(cr_vfe, 0x0b4) | 2);              /* frame based */
	wr(cr_vfe, 0xcec, 2);
	wr(cr_vfe, 0x080, 1);
	wr(cr_vfe, 0x4ac, 2);
	/* ISPIF: CSID1 -> VFE0 RDI0 */
	wr(cr_mux, 0x028, (rd(cr_mux, 0x028) & ~0xfu) | 1);
	uint32_t idle = rd(cr_ispif, 0x2d0);
	wr(cr_ispif, 0x244, (rd(cr_ispif, 0x244) & ~0x30u) | 0x10);
	wr(cr_ispif, 0x264, rd(cr_ispif, 0x264) | 1);
	wr(cr_ispif, 0x208, (rd(cr_ispif, 0x208) & ~0x03ffe000u) | 0x02492000u);
	wr(cr_ispif, 0x230, 0x02492000u);
	wr(cr_ispif, 0x01c, 1);
	wr(cr_ispif, 0x248, 0xfffffdffu);
	/* CSID1: 4 lanes from PHY 1, RAW10 on VC 0 */
	wr(cr_csid, 0x400 + 0x004, 0x00032103);
	wr(cr_csid, 0x400 + 0x008, 0x00020009);
	wr(cr_csid, 0x400 + 0x014, (rd(cr_csid, 0x400 + 0x014) & ~0xffu) | 0x2b);
	wr(cr_csid, 0x400 + 0x024, 0x23);
	wr(cr_csid, 0x400 + 0x068, 0xffffffffu);
	/* CSIPHY1: D-PHY lanes */
	wr(cr_phy, 0x814, 0xd5);
	wr(cr_phy, 0x818, 0x01);
	wr(cr_phy, 0x81c, 0x02);
	wr(cr_phy, 0x800, 0x00);
	static const uint32_t lanes[5] = { 0x000, 0x200, 0x400, 0x600, 0x700 };
	for (unsigned i = 0; i < 5; i++) {
		uint32_t l = lanes[i];
		wr(cr_phy, l + 0x00, 0xd7);
		wr(cr_phy, l + 0x04, 0x08);
		wr(cr_phy, l + 0x08, 0x14);                     /* settle, the vendor table's */
		wr(cr_phy, l + 0x10, 0x52);
		wr(cr_phy, l + 0x2c, 0x01);
		wr(cr_phy, l + 0x30, 0x02);
		wr(cr_phy, l + 0x34, 0x03);
		wr(cr_phy, l + 0x38, 0x01);
		wr(cr_phy, l + 0x1c, 0x0a);
		wr(cr_phy, l + 0x3c, 0xb8);
	}
	wr(cr_phy, 0x700, 0xc0);
	wr(cr_phy, 0x70c, 0xa5);
	wr(cr_phy, 0x728, 0x04);
	for (uint32_t o = 0x82c; o <= 0x854; o += 4) {
		wr(cr_phy, o, 0);
	}
	printf("LV CAM: rdi: path set (buffer 0x%llx, ispif rdi0 status before 0x%x)\n", cr_buf_pa, idle);
	return true;
}

/* while the sensor streams: what the blocks latch, every 10 ms */
static void
cam_rdi_watch(unsigned ms)
{
	uint32_t sof = 0, done = 0, ovf = 0, viol = 0, csid = 0, isp = 0, phy[11] = { 0 }, pp = 0, ppflips = 0, s0all = 0, s1all = 0;
	uint32_t first_sof = 0, first_done = 0;

	pp = rd(cr_vfe, 0x338) & 1;
	for (unsigned t = 0; t < ms; t += 10) {
		uint32_t s0 = rd(cr_vfe, 0x06c), s1 = rd(cr_vfe, 0x070);
		wr(cr_vfe, 0x064, s0);
		wr(cr_vfe, 0x068, s1);
		wr(cr_vfe, 0x058, 1);
		s0all |= s0;
		s1all |= s1;
		if (s1 & (1u << 29)) {
			sof++;
			first_sof = first_sof ? first_sof : t + 1;
		}
		if (s0 & (1u << 8)) {
			done++;
			first_done = first_done ? first_done : t + 1;
		}
		ovf += (s1 >> 9) & 1;
		viol += (s1 >> 7) & 1;
		uint32_t c = rd(cr_csid, 0x400 + 0x06c);
		wr(cr_csid, 0x400 + 0x064, c);
		csid |= c;
		uint32_t is = rd(cr_ispif, 0x21c);
		wr(cr_ispif, 0x230, is);
		wr(cr_ispif, 0x01c, 1);
		isp |= is;
		for (unsigned i = 0; i < 11; i++) {
			uint32_t p = rd(cr_phy, 0x8b0 + 4 * i);
			phy[i] |= p;
			wr(cr_phy, 0x858 + 4 * i, p);
		}
		wr(cr_phy, 0x828, 1);
		wr(cr_phy, 0x828, 0);
		uint32_t np = rd(cr_vfe, 0x338) & 1;
		ppflips += np != pp;
		pp = np;
		IOSleep(10);
	}
	printf("LV CAM: rdi: %u ms: VFE start-of-frame %u (first %u ms), frames written %u (first %u ms), overflow %u, violation %u "
	    "(0x%x), ping-pong flips %u; status OR: vfe 0x%08x 0x%08x, csid 0x%08x, ispif 0x%08x, rdi0 0x%x\n", ms, sof,
	    first_sof ? first_sof - 1 : 0, done, first_done ? first_done - 1 : 0, ovf, viol, rd(cr_vfe, 0x07c), ppflips, s0all, s1all,
	    csid, isp, rd(cr_ispif, 0x2d0));
	printf("LV CAM: rdi: csiphy status OR %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x %02x\n", phy[0] & 0xff, phy[1] & 0xff,
	    phy[2] & 0xff, phy[3] & 0xff, phy[4] & 0xff, phy[5] & 0xff, phy[6] & 0xff, phy[7] & 0xff, phy[8] & 0xff, phy[9] & 0xff,
	    phy[10] & 0xff);
}

static bool
cam_rdi_off(void)
{
	/* CSIPHY lanes off, ISPIF frame boundary off, VFE bus halt and reset, CSID reset */
	wr(cr_phy, 0x814, 0);
	wr(cr_phy, 0x818, 0);
	wr(cr_ispif, 0x248, 0xfffffcffu);
	for (int i = 0; i < 100 && (rd(cr_ispif, 0x2d0) & 0xf) != 0xf; i++) {
		IOSleep(1);
	}
	wr(cr_vfe, 0xcec, 1);                                   /* write master 0 off */
	wr(cr_vfe, 0x400, 1);
	bool halted = cam_irq_wait(cr_vfe, 0x070, 1u << 8, 100);
	wr(cr_vfe, 0x400, 0);
	wr(cr_vfe, 0x05c, 0x80000000u);
	wr(cr_vfe, 0x060, 0);
	wr(cr_vfe, 0x064, 0xffffffffu);
	wr(cr_vfe, 0x068, 0xffffffffu);
	wr(cr_vfe, 0x058, 1);
	wr(cr_vfe, 0x018, 0x3ff);
	(void)cam_irq_wait(cr_vfe, 0x06c, 1u << 31, 50);
	wr(cr_csid, 0x400 + 0x010, 0x7fff);
	IOSleep(2);
	cam_rdi_clk_off();
	/* the frame */
	const uint8_t *b = (const uint8_t *)cr_buf;
	uint32_t changed = 0, first = ~0u, last = 0;
	uint64_t sum = 0;
	for (uint32_t i = 0; i < RDI_STRIDE * RDI_H; i++) {
		if (b[i] != 0xa5) {
			changed++;
			first = first == ~0u ? i : first;
			last = i;
		}
		sum += b[i];
	}
	uint32_t beyond = 0;
	for (uint32_t i = RDI_STRIDE * RDI_H; i < RDI_BUF; i++) {
		beyond += b[i] != 0xa5;
	}
	printf("LV CAM: rdi: bus %s; buffer: %u of %u bytes written (first %u, last %u), %u beyond the frame, mean %llu\n",
	    halted ? "halted" : "NOT halted", changed, RDI_STRIDE * RDI_H, first, last, beyond, sum / (RDI_STRIDE * RDI_H));
	return changed > RDI_STRIDE * RDI_H / 4;
}

static void
cam_raw_run(void)
{'''),
    (r'''	(void)cam_reg(1, 0x10, 0x0005, 2, 1, &fc[0]);
	bad += cam_write_table(&cam_start, "start");''', r'''	(void)cam_reg(1, 0x10, 0x0005, 2, 1, &fc[0]);
	(void)PE_parse_boot_argn("lv_cam_rdi", &cam_rdi, sizeof(cam_rdi));
	/* exposure (lines) and analog gain (0x20 = 1x), SMIA registers 0x0202 / 0x0204: lv_cam_exp, lv_cam_gain */
	uint32_t exp = 2000, gain = 0x80;
	(void)PE_parse_boot_argn("lv_cam_exp", &exp, sizeof(exp));
	(void)PE_parse_boot_argn("lv_cam_gain", &gain, sizeof(gain));
	{
		uint8_t e[4] = { 0x02, 0x02, (uint8_t)(exp >> 8), (uint8_t)exp }, g[4] = { 0x02, 0x04, (uint8_t)(gain >> 8), (uint8_t)gain };
		int re = cci_write(1, 0x10, e, 4), rg = cci_write(1, 0x10, g, 4);
		printf("LV CAM: exposure %u lines (%d), analog gain 0x%x (%d)\n", exp, re, gain, rg);
	}
	bool rdi = cam_rdi != 0 && cam_res >= 2 && cam_rdi_on();
	bad += cam_write_table(&cam_start, "start");
	if (rdi) {
		cam_rdi_watch(2000);
	}'''),
    (r'''	(void)cam_write_table(&cam_stop, "stop");
}''', r'''	(void)cam_write_table(&cam_stop, "stop");
	IOSleep(50);
	if (rdi && cam_rdi_off()) {
		lv_usb_shot_raw(cr_buf_pa, RDI_W, RDI_H, RDI_STRIDE);
		printf("LV CAM: rdi: the frame goes to the host (RAW10, %u x %u, %u bytes a line)\n", RDI_W, RDI_H, RDI_STRIDE);
	}
}'''),
])
print('mk_camraw2: ok')
