"""lavender: Venus video codec, stage 3a - a translating Venus SMMU context (patch 1324, on top of 1323).

docs/VIDEO-PLAN.md step 3. iOS hands the decoder its output IOSurfaces: ordinary pages, not contiguous, possibly
above 4 GB. Venus can write them in place only through a translating SMMU context. Stage 1 gave the Venus
streams an identity bank (CB16, SCTLR.M=0); lv_venus_iommu=1 turns it into a translating one:

  AArch64 stage 1, 4 KB granule, 32-bit IOVA (T0SZ 32, walk from level 1, 4 entries), 36-bit output (TCR2
  PASize 1; IDR2 OAS is 36 bits), tables and mappings Normal non-cacheable (MAIR attr0 0x44: Venus is not
  IO-coherent), TTBR1 off, tables in the modem pool.
    IOVA 0x00000000..0xBFFFFFFF  identity, 1 GB blocks: firmware, HFI region and modem-pool buffers keep the
                                 addresses stages 1 and 2 gave them
    IOVA 0xC0000000..0xFFFFFFFF  a window mapped page by page (L2 table, L3 tables on demand from the pool)
  The bank is programmed the way Linux's arm-smmu does it: SCTLR M|TRE|AFE|CFRE|CFIE (faults terminate, never
  stall: vi1 with CFCFG stalled the MMSS bus and iOS never reached SpringBoard), CBAR BPSHCFG non-shareable,
  TCR SH0 outer shareable, TCR2 SEP upstream, TTBR0 as one 64-bit write. Runs vi2-vi6 without those four
  settings faulted on every walk, the SMMU's own ATS1PR too (PAR 0x203), whatever the tables held or where
  they were; vi7 with them translates (which of the four matters was not isolated). An ATS1PR probe of one
  identity and one window address is logged at setup; FSR/FAR/FSYNR0 and GFSR when a step gets no answer.

The stage-2 test decode then takes its output buffers from ordinary cacheable kernel pages (not contiguous,
anywhere in RAM), maps them into the window, and cleans/invalidates the CPU cache around Venus' writes. Same
CRC check: runs vi7/vi8 bit-exact (H.264 and HEVC) into pages above 4 GB (PA 0x10e928000).

boot-args: lv_venus_iommu=1 (default 0: the identity bank of stage 1).

usage: python mk_venus3.py XNU_TREE
"""
import sys

tree = sys.argv[1]
VENUS = f'{tree}/iokit/Kernel/arm/LavenderVenus.cpp'


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


IOMMU = r'''/* ---------------------------------------------------------------- Venus IOMMU (mk_venus3.py) */

/*
 * lv_venus_iommu=1: the Venus context bank translates. IOVA 0..3 GB identity (1 GB blocks), 3..4 GB a window
 * for buffers anywhere in RAM, mapped page by page. Tables in the modem pool (Normal NC, walked NC).
 */
#define IOVA_WIN            0xC0000000u
#define PTE_AF              (1ull << 10)
#define PTE_AP_RW           (1ull << 6)         /* AP[2:1] = 01: read/write, any privilege */
#define PTE_ATTR_NC         (0ull << 2)         /* AttrIndx 0: MAIR attr0 = 0x44 */
#define PTE_BLOCK           1ull                /* level 1/2 block */
#define PTE_TABLE           3ull                /* level 1/2 table */
#define PTE_PAGE            3ull                /* level 3 page */

static volatile uint64_t *pt_l1, *pt_l2, *pt_l3[512];
static uint64_t pt_l1_pa;
static uint32_t s_cbp, s_iova_next = IOVA_WIN;
static bool s_iommu;
static IOLock *s_iommu_lock;

/* one plain 64-bit str/ldr (TTBR0, ATS1PR, PAR) */
static void
sw64(uint32_t off, uint64_t v)
{
	volatile uint8_t *a = msmmu + off;
	__asm__ volatile ("dsb sy\n\tstr %0, [%1]\n\tdsb sy" :: "r"(v), "r"(a) : "memory");
}

static uint64_t
sr64(uint32_t off)
{
	uint64_t v;
	volatile uint8_t *a = msmmu + off;
	__asm__ volatile ("dsb sy\n\tldr %0, [%1]" : "=r"(v) : "r"(a) : "memory");
	return v;
}

/* the SMMU's own translation of iova (ATS1PR -> PAR) */
static void
iommu_ats(uint32_t iova)
{
	sw64(s_cbp + 0x800, iova & ~0xfffu);    /* CB_ATS1PR */
	for (int n = 0; n < 10000 && (sr(s_cbp + 0x8f0) & 1); n++) {   /* CB_ATSR active */
		IODelay(1);
	}
	uint64_t par = sr64(s_cbp + 0x50);
	LOG("IOMMU: ATS1PR %#x -> PAR %#llx (%s)", iova, par, (par & 1) ? "fault" : "ok");
}

static volatile uint64_t *
pt_page(uint64_t *pa)
{
	uint64_t p = 0;
	uint8_t *va = (uint8_t *)topaz_pool_alloc(2 * 4096, &p);       /* zeroed, Normal NC */
	if (va == NULL) {
		return NULL;
	}
	uint64_t a = (p + 4095) & ~4095ull;
	*pa = a;
	return (volatile uint64_t *)(va + (a - p));
}

static void
iommu_tlb_flush(void)
{
	__asm__ volatile ("dsb sy" ::: "memory");
	sw(s_cbp + 0x618, 0);                   /* CB_TLBIALL */
	sw(s_cbp + 0x7f0, 0);                   /* CB_TLBSYNC */
	for (int i = 0; i < 100000 && (sr(s_cbp + 0x7f4) & 1); i++) {
		IODelay(1);
	}
}

/* program bank cbp (its SCTLR off) as a translating one; true if the registers took it */
static bool
iommu_enable(uint32_t cbp)
{
	uint64_t l2_pa = 0;
	pt_l1 = pt_page(&pt_l1_pa);
	pt_l2 = pt_page(&l2_pa);
	if (pt_l1 == NULL || pt_l2 == NULL) {
		LOG("IOMMU: no pool memory for the tables");
		return false;
	}
	for (uint64_t g = 0; g < 3; g++) {
		pt_l1[g] = (g << 30) | PTE_AF | PTE_AP_RW | PTE_ATTR_NC | PTE_BLOCK;
	}
	pt_l1[3] = l2_pa | PTE_TABLE;
	__asm__ volatile ("dsb sy" ::: "memory");
	s_cbp = cbp;
	s_iommu_lock = IOLockAlloc();
	uint32_t cb = (cbp >> 12) - 32;
	/* as Linux's arm-smmu: see mk_venus3.py (vi2-vi6 faulted on every walk without these) */
	sw(0x1000 + 4 * cb, 0x0001f000u | (3u << 8));   /* CBAR: S1 + S2 bypass, MemAttr WB, BPSHCFG non-shareable */
	sw(cbp + 0x10, 1u | (7u << 15));        /* TCR2: PASize 36 bits, SEP upstream */
	sw64(cbp + 0x20, pt_l1_pa);             /* TTBR0, ASID 0 */
	sw(cbp + 0x30, 32u | (2u << 12) | (1u << 23) | (1u << 31));  /* TCR: T0SZ 32, SH0 outer, NC walks, 4 KB, EPD1 */
	sw(cbp + 0x34, 0);                      /* CONTEXTIDR */
	sw(cbp + 0x38, 0x44);                   /* MAIR0: attr0 Normal NC */
	sw(cbp + 0x3c, 0);
	iommu_tlb_flush();
	sw(cbp + 0x58, 0xffffffff);             /* FSR clear */
	sw(cbp + 0x0, 0x67);                    /* SCTLR: M, TRE, AFE, CFRE, CFIE; CFCFG 0: faults terminate */
	uint32_t sctlr = sr(cbp);
	LOG("IOMMU: tables at %#llx; SCTLR %#x TTBR0 %#llx TCR %#x TCR2 %#x MAIR0 %#x CBAR %#x", pt_l1_pa, sctlr,
	    sr64(cbp + 0x20), sr(cbp + 0x30), sr(cbp + 0x10), sr(cbp + 0x38), sr(0x1000 + 4 * cb));
	iommu_ats(0x96200000u);                 /* identity: ok */
	iommu_ats(IOVA_WIN);                    /* window, nothing mapped yet: fault */
	sw(cbp + 0x58, 0xffffffff);
	return sctlr == 0x67;
}

/* map size bytes of md at a fresh window IOVA (one guard page after); 0 on failure */
static uint32_t
iommu_map_md(IOMemoryDescriptor *md, uint32_t size)
{
	size = (size + 4095) & ~4095u;
	IOLockLock(s_iommu_lock);
	uint32_t iova = s_iova_next;
	if ((uint64_t)iova + size + 4096 > 0x100000000ull) {
		IOLockUnlock(s_iommu_lock);
		return 0;
	}
	for (uint32_t off = 0; off < size; off += 4096) {
		uint64_t len = 0, pa = md->getPhysicalSegment(off, &len, kIOMemoryMapperNone);
		uint32_t v = iova + off, i2 = (v - IOVA_WIN) >> 21, i3 = (v >> 12) & 511;
		if (pa == 0) {
			IOLockUnlock(s_iommu_lock);
			return 0;
		}
		if (pt_l3[i2] == NULL) {
			uint64_t l3_pa = 0;
			pt_l3[i2] = pt_page(&l3_pa);
			if (pt_l3[i2] == NULL) {
				IOLockUnlock(s_iommu_lock);
				return 0;
			}
			pt_l2[i2] = l3_pa | PTE_TABLE;
		}
		pt_l3[i2][i3] = (pa & ~0xfffull) | PTE_AF | PTE_AP_RW | PTE_ATTR_NC | PTE_PAGE;
	}
	s_iova_next = iova + size + 4096;
	iommu_tlb_flush();
	IOLockUnlock(s_iommu_lock);
	return iova;
}

static void
iommu_fault_log(const char *when)
{
	if (msmmu == NULL || s_cbp == 0) {
		return;
	}
	LOG("%s: SMMU GFSR %#x GFSYNR0 %#x GFSYNR1 %#x; bank FSR %#x FAR %#x_%08x FSYNR0 %#x", when, sr(0x48), sr(0x50),
	    sr(0x54), sr(s_cbp + 0x58), sr(s_cbp + 0x64), sr(s_cbp + 0x60), sr(s_cbp + 0x68));
}

/* ---------------------------------------------------------------- MMSS SMMU */
'''

patch(VENUS, '''#include <IOKit/IOMemoryDescriptor.h>
''', '''#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLocks.h>
''')
patch(VENUS, '''extern "C" void     lv_venus_start(void);
''', '''extern "C" void     lv_venus_start(void);
extern "C" void     sweet_dcache_flush(vm_offset_t addr, unsigned length);     /* osfmk/arm/caches.c: dc civac */
''')
patch(VENUS, '''/* ---------------------------------------------------------------- MMSS SMMU */
''', IOMMU)
patch(VENUS, '''	sw(cbp + 0x0, 0xe0);                    /* SCTLR: CFCFG|CFIE|CFRE, M off */
''', '''	sw(cbp + 0x0, 0xe0);                    /* SCTLR: CFCFG|CFIE|CFRE, M off */
	uint32_t iommu = 0;
	PE_parse_boot_argn("lv_venus_iommu", &iommu, sizeof(iommu));
	s_cbp = cbp;
	if (iommu) {
		s_iommu = iommu_enable(cbp);
		LOG("IOMMU: %s", s_iommu ? "the Venus bank translates" : "NOT taken: identity bank");
		if (!s_iommu) {
			sw(cbp + 0x0, 0xe0);
		}
	}
''')
# test decode: output buffers from ordinary kernel pages through the window
patch(VENUS, '''	for (unsigned i = 0; i < s_nout; i++) {
		s_out_va[i] = dma_alloc(s_out_size, rout->align, &s_out_pa[i]);
''', '''	for (unsigned i = 0; i < s_nout && s_iommu; i++) {
		IOBufferMemoryDescriptor *m = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task, kIODirectionInOut,
		    s_out_size, 4096);
		if (m == NULL) {
			break;
		}
		s_out_va[i] = (uint8_t *)m->getBytesNoCopy();
		bzero(s_out_va[i], s_out_size);
		sweet_dcache_flush((vm_offset_t)s_out_va[i], s_out_size);
		s_out_pa[i] = iommu_map_md(m, s_out_size);
		if (i == 0) {
			LOG("t=%u IOMMU: output buffer 0 = kernel pages (first PA %#llx) at IOVA %#x", ms(),
			    m->getPhysicalSegment(0, NULL, kIOMemoryMapperNone), s_out_pa[0]);
		}
		if (s_out_pa[i] == 0) {
			LOG("IOMMU: mapping output buffer %u failed", i);
			return false;
		}
	}
	for (unsigned i = 0; i < s_nout && !s_iommu; i++) {
		s_out_va[i] = dma_alloc(s_out_size, rout->align, &s_out_pa[i]);
''')
patch(VENUS, '''		LOG("t=%u no SYS_INIT answer (cmd rd %u wr %u, msg rd %u wr %u, arg0 %#x)", ms(), qh(0)->read_idx,''', '''		iommu_fault_log("SYS_INIT");
		LOG("t=%u no SYS_INIT answer (cmd rd %u wr %u, msg rd %u wr %u, arg0 %#x)", ms(), qh(0)->read_idx,''')
patch(VENUS, '''	if (idx >= 0 && filled >= T_FRAME) {
		crc = crc32b(s_out_va[idx], T_FRAME);''', '''	if (idx >= 0 && filled >= T_FRAME) {
		if (s_iommu) {
			sweet_dcache_flush((vm_offset_t)s_out_va[idx], T_FRAME);       /* Venus wrote around the cache */
		}
		crc = crc32b(s_out_va[idx], T_FRAME);''')
patch(VENUS, '''		if (s_ebd == before) {
			sfr_log();''', '''		if (s_ebd == before) {
			iommu_fault_log("no EBD");
			sfr_log();''')
patch(VENUS, '''	LOG("t=%u TEST DECODE %s %s", ms(), ts->name, s_ok == T_FRAMES ? "PASSED" : "FAILED");''', '''	if (s_ok != T_FRAMES) {
		iommu_fault_log("failed");
	}
	LOG("t=%u TEST DECODE %s %s%s", ms(), ts->name, s_ok == T_FRAMES ? "PASSED" : "FAILED",
	    s_iommu ? " (outputs through the IOMMU window)" : "");''')
print('ok')
