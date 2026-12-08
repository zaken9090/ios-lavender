"""lavender: Venus video codec, stage 3a - a translating Venus SMMU context (patch 1324, on top of 1323).

docs/VIDEO-PLAN.md step 3. iOS hands the decoder its output IOSurfaces: ordinary pages, not contiguous, possibly
above 4 GB. Venus can write them in place only through a translating SMMU context. Stage 1 gave the Venus
streams an identity bank (CB16, SCTLR.M=0); lv_venus_iommu=1 turns it into a translating one:

  AArch64 stage 1, 4 KB granule, 32-bit IOVA (T0SZ 32; this SMMU walks from level 0 anyway), 36-bit output (TCR2
  PASize 1; IDR2 OAS is 36 bits), table walks and mappings Normal non-cacheable (MAIR attr0 0x44: Venus is not
  IO-coherent), TTBR1 off.
    IOVA 0x00000000..0xBFFFFFFF  identity, 1 GB blocks: firmware, HFI region and modem-pool buffers keep the
                                 addresses stages 1 and 2 gave them
    IOVA 0xC0000000..0xFFFFFFFF  a window mapped page by page (L2 table, L3 tables on demand from the pool)
  Faults: the bank's FSR/FAR/FSYNR0 and the global GFSR/GFSYNR are logged when a step gets no answer.

The stage-2 test decode then takes its output buffers from ordinary cacheable kernel pages (not contiguous,
anywhere in RAM), maps them into the window, and cleans/invalidates the CPU cache around Venus' writes. Same
CRC check: bit-exact output through the window proves the translation.

boot-args: lv_venus_iommu=1 (default 0: the identity bank of stage 1); lv_venus_t0sz=N (default 16: walk from
           level 0; 25..32: TTBR0 at the level 1 table); lv_venus_ptmem=0 tables in the modem pool (default 1: iOS RAM).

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
#define PTE_BLOCK           1ull
#define PTE_TABLE           3ull

static volatile uint64_t *pt_l0, *pt_l1, *pt_l2, *pt_l3[512];
static uint64_t pt_l0_pa, pt_l1_pa;
static uint32_t s_cbp, s_iova_next = IOVA_WIN;
static bool s_iommu;
static IOLock *s_iommu_lock;

/* one plain 64-bit str (TTBR, ATS1PR): the hypervisor may forward only whole-register writes */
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

/* the SMMU's own translation of iova (ATS1PR -> PAR), to see what the hardware walks */
static void
iommu_ats(uint32_t iova)
{
	sw64(s_cbp + 0x800, iova & ~0xfffu);    /* CB_ATS1PR */
	int n;
	for (n = 0; n < 10000 && (sr(s_cbp + 0x8f0) & 1); n++) {       /* CB_ATSR active */
		IODelay(1);
	}
	uint64_t par = sr64(s_cbp + 0x50);
	LOG("IOMMU: ATS1PR %#x -> PAR %#llx (%s, %d us); FSR %#x", iova, par, (par & 1) ? "FAULT" : "ok", n,
	    sr(s_cbp + 0x58));
}

/*
 * Table pages. lv_venus_ptmem=1 (default): iOS RAM, one contiguous page below 4 GB, cacheable, cleaned after
 * every change (pt_sync). vi2-vi5: tables in the modem pool were never walked (the SMMU's own ATS1PR faulted
 * at once whatever they held). 0: the modem pool (Normal NC).
 */
static uint32_t s_ptmem = 1;

static volatile uint64_t *
pt_page(uint64_t *pa)
{
	if (s_ptmem) {
		IOBufferMemoryDescriptor *m = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(kernel_task,
		    kIODirectionInOut | kIOMemoryPhysicallyContiguous, 4096, 0x00000000fffff000ull);
		if (m == NULL) {
			return NULL;
		}
		uint8_t *va = (uint8_t *)m->getBytesNoCopy();
		bzero(va, 4096);
		sweet_dcache_flush((vm_offset_t)va, 4096);
		*pa = m->getPhysicalSegment(0, NULL, kIOMemoryMapperNone);
		return (volatile uint64_t *)va;
	}
	uint64_t p = 0;
	uint8_t *va = (uint8_t *)topaz_pool_alloc(2 * 4096, &p);       /* zeroed */
	if (va == NULL) {
		return NULL;
	}
	uint64_t a = (p + 4095) & ~4095ull;
	*pa = a;
	return (volatile uint64_t *)(va + (a - p));
}

static void
pt_sync(volatile uint64_t *t)
{
	__asm__ volatile ("dsb sy" ::: "memory");
	if (s_ptmem && t != NULL) {
		sweet_dcache_flush((vm_offset_t)t, 4096);
	}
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
	PE_parse_boot_argn("lv_venus_ptmem", &s_ptmem, sizeof(s_ptmem));
	pt_l0 = pt_page(&pt_l0_pa);
	pt_l1 = pt_page(&pt_l1_pa);
	pt_l2 = pt_page(&l2_pa);
	if (pt_l0 == NULL || pt_l1 == NULL || pt_l2 == NULL) {
		LOG("IOMMU: no pool memory for the tables");
		return false;
	}
	for (uint64_t g = 0; g < 3; g++) {
		pt_l1[g] = (g << 30) | PTE_AF | PTE_AP_RW | PTE_ATTR_NC | PTE_BLOCK;
	}
	pt_l1[3] = l2_pa | PTE_TABLE;
	/* level 0 entry 0 covers 512 GB: the walk from level 0 (T0SZ <= 24) */
	pt_l0[0] = pt_l1_pa | PTE_TABLE;
	pt_sync(pt_l0);
	pt_sync(pt_l1);
	pt_sync(pt_l2);
	s_cbp = cbp;
	s_iommu_lock = IOLockAlloc();
	sw(cbp + 0x38, 0x44);                   /* MAIR0: attr0 Normal NC */
	sw(cbp + 0x3c, 0);
	/*
	 * TTBR0 as one 64-bit write. vi2/vi3: written as two 32-bit halves it read back right, yet every walk
	 * faulted at level 0 whatever the table held: the hypervisor's copy, not the hardware's.
	 */
	/*
	 * lv_venus_t0sz (default 16: 48-bit IOVA, the walk starts at level 0 by any reading of the rules; IOVAs stay
	 * below 4 GB). 25..32 start at level 1: TTBR0 then points at the level 1 table.
	 */
	uint32_t t0sz = 16;
	PE_parse_boot_argn("lv_venus_t0sz", &t0sz, sizeof(t0sz));
	uint64_t ttbr = t0sz <= 24 ? pt_l0_pa : pt_l1_pa;
	sw64(cbp + 0x20, ttbr);
	sw(cbp + 0x10, 1u | (7u << 15));        /* TCR2: PASize 36 bits, SEP upstream (as Linux) */
	uint32_t cb = (cbp >> 12) - 32;
	sw(0x1000 + 4 * cb, 0x0001f000u | (3u << 8));   /* CBAR: + BPSHCFG non-shareable (as Linux) */
	sw(cbp + 0x34, 0);                      /* CONTEXTIDR */
	/*
	 * TCR: T0SZ, NC non-shareable walks, TG0 4 KB, EPD1; bit 31 is TG1 = 4 KB (EAE in the AArch32 layout).
	 * vi4: with T0SZ 32 the SMMU's own ATS1PR faulted too (PAR 0x203), whichever level the table started at.
	 */
	sw(cbp + 0x30, t0sz | (2u << 12) | (1u << 23) | (1u << 31));     /* + SH0 outer shareable (Linux, NC walks) */
	iommu_tlb_flush();
	/*
	 * SCTLR: M, CFIE, CFRE; CFCFG 0 = a faulting transaction is terminated, not stalled. vi1 (stage 1's 0xe0
	 * plus M, CFCFG 1): Venus' first access stalled and iOS never reached SpringBoard (MMSS bus held).
	 */
	sw(cbp + 0x0, 0x67);                    /* + TRE, AFE: Linux's set */
	uint64_t ttbr64 = ttbr;
	uint32_t sctlr = sr(cbp), ttbr_rd = sr(cbp + 0x20), tcr = sr(cbp + 0x30), tcr2 = sr(cbp + 0x10), mair = sr(cbp + 0x38);
	LOG("IOMMU: TTBR0 table at %#llx (T0SZ %u, %s); SCTLR %#x TTBR0 %#x TCR %#x TCR2 %#x MAIR0 %#x", ttbr64, t0sz, s_ptmem ? "iOS RAM" : "modem pool", sctlr, ttbr_rd, tcr, tcr2, mair);
	LOG("IOMMU: CBA2R %#x CBAR %#x TTBR0 (64-bit read) %#llx", sr(0x1000 + 0x800 + 4 * ((cbp >> 12) - 32)),
	    sr(0x1000 + 4 * ((cbp >> 12) - 32)), sr64(cbp + 0x20));
	iommu_ats(0x96200000u);
	iommu_ats(IOVA_WIN);
	sw(cbp + 0x58, 0xffffffff);             /* FSR clear */
	return sctlr == 0x67 && ttbr_rd == (uint32_t)ttbr64;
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
		pt_l3[i2][i3] = (pa & ~0xfffull) | PTE_AF | PTE_AP_RW | PTE_ATTR_NC | PTE_TABLE;
	}
	for (uint32_t i2 = (iova - IOVA_WIN) >> 21; i2 <= (iova + size - 1 - IOVA_WIN) >> 21; i2++) {
		pt_sync(pt_l3[i2]);
	}
	pt_sync(pt_l2);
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
	if (iommu && s_iommu) {
		LOG("t=%u IOMMU: idle 1 s", ms());
		IOSleep(1000);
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
