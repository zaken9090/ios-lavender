"""lavender: Venus video codec, stage 1 - power, firmware through TrustZone, HFI SYS_INIT (patch 1322).

docs/VIDEO-PLAN.md step 1. SDM660 has Venus 4.4 (HFI 3xx, one decode core) at 0x0CC00000. Nothing in
the kernel used it: video decodes in software. This patch brings the core up and talks HFI with its
firmware; nothing in iOS uses it yet (that is AppleD5500 emulation, a later step).

Sequence (Linux mainline drivers/media/platform/qcom/venus + msm-4.4 msm_vidc for SDM660):
  power   MMCC (0x0C8C0000): venus GDSC 0x1024 (+ RETAIN_MEM/PERIPH in CBCRs 0x1028/0x1034/0x1048),
          branches mnoc_ahb 0x5024, bimc_smmu ahb/axi 0xe004/0xe008, video ahb 0x1030, axi 0x1034,
          throttle axi 0x118c, core 0x1028; core0 GDSC 0x1040; vcodec0 branch 0x1048 between
          WRAPPER_VDEC_VCODEC_POWER_CONTROL 0 and 1. The core clock root stays as the boot left it
          (critical in Linux); lv_venus_rcg=CFG sets CMD_RCGR+4 (0x508 = GPLL0/4.5 = 133 MHz).
  firmware image/venus.mdt + .bNN from the modem partition (TopazModem's FAT reader): PAS 9
          init_image (metadata in the modem pool), mem_setup when relocatable, segments copied into
          lv_venus_fw (default 0x98000000, 8 MB, low RAM nobody uses, outside iOS's), auth_and_reset;
          then MP VIDEO_VAR (0, 0x79000000, 0x01000000, 0x28000000) and BOOT set_remote_state(1, 0).
  SMMU    MMSS SMMU (0x0CD00000) as found: client bypass or unmatched-stream bypass needs nothing;
          otherwise the 20 non-secure Venus SIDs (DT venus_ns) get an identity context bank (M=0),
          one SMR each (lv_venus_smmu=2: one SMR 0x400 mask 0x3f; 0: never write). Every access is a
          plain ldr/str (the hypervisor emulates SMMU registers, see the GPU SMMU notes).
  HFI     queue table + 3 rings (0xC8000 each) + SFR in lv_venus_mem (default 0x98800000, 3 MB UC
          region, Normal NC; Venus is not IO-coherent), VBIF presets, UC_REGION/SCIACMDARG1/2,
          SFR_ADDR, WRAPPER_INTR_MASK 8, VIDC_CTRL_INIT 1, poll SCIACMDARG0; SYS_INIT, SYS debug
          config (queue mode), SYS_GET_PROPERTY image version; messages polled (no IRQ yet).

boot-args:
  lv_venus=N     0 off (default), 1 read-only probe (clocks, GDSCs, SMMU, firmware files), 2 + power
                 (no Venus register read before the firmware runs), 3 + firmware, 4 + SMMU (then 3 s
                 idle), 5 + HFI SYS_INIT; steps sleep after their log line so the USB log gets out
                 before a hang (vn4/vn4b hung somewhere after the SMMU writes, the tail of the log lost)
  lv_venus_fw=PA, lv_venus_mem=PA (default 0: 3 MB from the modem pool, 0x96000000 + ...; vn5 hung
                 at once mapping/zeroing 0x98800000), lv_venus_rcg=CFG, lv_venus_smmu=0|1|2, lv_venus_dbg=MASK (0x3f)
Log lines start with "LV VENUS".

usage: python mk_venus1.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


open(f'{tree}/iokit/Kernel/arm/LavenderVenus.cpp', 'w', newline='\n').write(r'''/*
 * lavender: Qualcomm Venus 4.4 (SDM660 video codec) bring-up, stage 1 (xnu/src/mk_venus1.py).
 * Power, firmware through TrustZone (PAS 9), MMSS SMMU identity for the Venus streams, HFI 3xx SYS_INIT.
 */
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <kern/clock.h>
#include <kern/thread.h>
#include <pexpert/pexpert.h>
#include <sys/param.h>

#define LOG(fmt, ...)       IOLog("LV VENUS: " fmt "\n", ##__VA_ARGS__)

extern "C" vm_offset_t ml_io_map(vm_offset_t phys_addr, vm_size_t size);
extern "C" vm_offset_t ml_io_map_wcomb(vm_offset_t phys_addr, vm_size_t size);
extern "C" void    *topaz_pool_alloc(uint64_t size, uint64_t *pa);
extern "C" int64_t  topaz_part_fw_size(const char *path);
extern "C" bool     topaz_part_fw_read(const char *path, uint64_t off, void *dst, uint64_t n);
extern "C" void     lv_venus_start(void);

#define MMCC_PA             0x0C8C0000ull
#define VENUS_PA            0x0CC00000ull
#define VENUS_SIZE          0x00100000u
#define MSMMU_PA            0x0CD00000ull
#define MSMMU_SIZE          0x00040000u
#define VENUS_PAS_ID        9
#define FW_MAX              0x00800000u
#define UC_SIZE             0x00300000u         /* SHARED_QSIZE */
#define QTBL_SIZE           (24 + 3 * 56)       /* table header + 3 queue headers */
#define Q_SIZE              0x000C8000u         /* 1024 * 50 * 16 bytes per ring */
#define SFR_OFF             0x002FF000u         /* SFR: the last page of the UC region */

/* MMCC */
#define VENUS_GDSC          0x1024
#define VENUS_CORE0_GDSC    0x1040
#define VIDEO_CORE_RCG      0x1000
#define VIDEO_CORE_CBCR     0x1028
#define VIDEO_AHB_CBCR      0x1030
#define VIDEO_AXI_CBCR      0x1034
#define VIDEO_SUBCORE0_CBCR 0x1048
#define THROTTLE_AXI_CBCR   0x118c
#define MNOC_AHB_CBCR       0x5024
#define BIMC_SMMU_AHB_CBCR  0xe004
#define BIMC_SMMU_AXI_CBCR  0xe008
#define BIMC_SMMU_GDSC      0xe020

/* Venus (HFI 3xx, hfi_venus_io.h) */
#define VBIF_AXI_HALT_CTRL1 0x8020c
#define CPU_CS_A2HSOFTINTCLR 0xd201c
#define CPU_CS_CTRL_INIT    0xd2048
#define CPU_CS_ARG0         0xd204c
#define CPU_CS_ARG1         0xd2050
#define CPU_CS_ARG2         0xd2054
#define CPU_CS_SFR_ADDR     0xd205c
#define CPU_CS_UC_ADDR      0xd2064
#define CPU_CS_UC_SIZE      0xd2068
#define CPU_IC_SOFTINT      0xdf018
#define WRAPPER_HW_VERSION  0xe0000
#define WRAPPER_INTR_STATUS 0xe000c
#define WRAPPER_INTR_MASK   0xe0010
#define WRAPPER_INTR_CLEAR  0xe0014
#define WRAPPER_VDEC_POWER  0xe0048
#define WRAPPER_CPU_STATUS  0xe2014
#define WRAPPER_A9SS_RESET  0xe3000

#define SCM_FN(svc, cmd)    (0x42000000u | ((uint32_t)(svc) << 8) | (uint32_t)(cmd))
#define PT_LOAD             1
#define MDT_TYPE_MASK       (7u << 24)
#define MDT_TYPE_HASH       (2u << 24)
#define MDT_RELOCATABLE     (1u << 27)

struct vn_ehdr {
	uint8_t  e_ident[16];
	uint16_t e_type, e_machine;
	uint32_t e_version, e_entry, e_phoff, e_shoff, e_flags;
	uint16_t e_ehsize, e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx;
} __attribute__((packed));
struct vn_phdr {
	uint32_t p_type, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_flags, p_align;
} __attribute__((packed));

static volatile uint8_t *mmcc, *vb, *msmmu, *uc;
static uint64_t fw_pa = 0x98000000ull, mem_pa;   /* mem_pa 0: from the modem pool */
static uint64_t t0;

static unsigned
ms(void)
{
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	return (unsigned)(ns / 1000000);
}

static inline uint32_t
rd(volatile uint8_t *b, uint32_t o)
{
	return *(volatile uint32_t *)(b + o);
}

static inline void
wr(volatile uint8_t *b, uint32_t o, uint32_t v)
{
	__asm__ volatile ("dsb sy" ::: "memory");
	*(volatile uint32_t *)(b + o) = v;
	__asm__ volatile ("dsb sy" ::: "memory");
}

/* SMMU: one plain 32-bit ldr/str with one base register (the hypervisor decodes only those) */
static uint32_t
sr(uint32_t off)
{
	uint32_t v;
	volatile uint8_t *a = msmmu + off;
	__asm__ volatile ("dsb sy\n\tldr %w0, [%1]" : "=r"(v) : "r"(a) : "memory");
	return v;
}

static void
sw(uint32_t off, uint32_t v)
{
	volatile uint8_t *a = msmmu + off;
	__asm__ volatile ("dsb sy\n\tstr %w0, [%1]\n\tdsb sy" :: "r"(v), "r"(a) : "memory");
}

/* ---------------------------------------------------------------- TrustZone */

static void
smc(uint64_t a[8])
{
	register uint64_t x0 __asm__("x0") = a[0], x1 __asm__("x1") = a[1], x2 __asm__("x2") = a[2],
	    x3 __asm__("x3") = a[3], x4 __asm__("x4") = a[4], x5 __asm__("x5") = a[5], x6 __asm__("x6") = a[6],
	    x7 __asm__("x7") = a[7];
	__asm__ volatile ("smc #0"
	    : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3), "+r"(x4), "+r"(x5), "+r"(x6), "+r"(x7)
	    :
	    : "x8", "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16", "x17", "memory");
	a[0] = x0; a[1] = x1; a[2] = x2; a[3] = x3; a[4] = x4; a[5] = x5; a[6] = x6; a[7] = x7;
}

/* SMCCC SiP call, up to 4 value arguments in x2..x5; returns x0, *res1 = x1 */
static uint64_t
scm(uint32_t fn, uint64_t arginfo, uint64_t a, uint64_t b, uint64_t c, uint64_t d, uint64_t *res1)
{
	uint64_t args[8] = { fn, arginfo, a, b, c, d, 0, 0 };
	smc(args);
	for (int n = 0; args[0] == 1 && n < 100000; n++) {     /* interrupted: resume with the session in x6 */
		uint64_t again[8] = { 1, arginfo, a, b, c, d, args[6], 0 };
		memcpy(args, again, sizeof(args));
		smc(args);
	}
	*res1 = args[1];
	return args[0];
}

/* ---------------------------------------------------------------- clocks and power */

static const struct { uint32_t off; const char *name; } probe_regs[] = {
	{ VENUS_GDSC, "venus_gdsc" }, { VENUS_CORE0_GDSC, "core0_gdsc" }, { BIMC_SMMU_GDSC, "bimc_smmu_gdsc" },
	{ VIDEO_CORE_RCG, "core_rcg_cmd" }, { VIDEO_CORE_RCG + 4, "core_rcg_cfg" },
	{ VIDEO_CORE_CBCR, "core" }, { VIDEO_AHB_CBCR, "ahb" }, { VIDEO_AXI_CBCR, "axi" },
	{ THROTTLE_AXI_CBCR, "throttle_axi" }, { VIDEO_SUBCORE0_CBCR, "subcore0" }, { MNOC_AHB_CBCR, "mnoc_ahb" },
	{ BIMC_SMMU_AHB_CBCR, "bimc_smmu_ahb" }, { BIMC_SMMU_AXI_CBCR, "bimc_smmu_axi" },
};

static void
mmcc_dump(const char *when)
{
	char line[400];
	size_t n = 0;
	for (unsigned i = 0; i < sizeof(probe_regs) / sizeof(probe_regs[0]) && n < sizeof(line); i++) {
		n += snprintf(line + n, sizeof(line) - n, " %s %#x", probe_regs[i].name, rd(mmcc, probe_regs[i].off));
	}
	LOG("t=%u mmcc %s:%s", ms(), when, line);
}

static bool
branch_on(uint32_t off, const char *name, bool check)
{
	wr(mmcc, off, rd(mmcc, off) | 1u);
	if (!check) {
		return true;
	}
	for (int i = 0; i < 500; i++) {
		if ((rd(mmcc, off) & 0x80000000u) == 0) {
			return true;
		}
		IODelay(1);
	}
	LOG("clock %s (%#x) NOT on: %#x", name, off, rd(mmcc, off));
	return false;
}

static bool
gdsc_on(uint32_t off, const char *name)
{
	uint32_t before = rd(mmcc, off);
	if (before & 0x80000000u) {
		LOG("%s already on (%#x)", name, before);
		return true;
	}
	wr(mmcc, off, before & ~1u);                    /* SW_COLLAPSE off */
	for (int i = 0; i < 10000; i++) {
		if (rd(mmcc, off) & 0x80000000u) {
			LOG("%s on after %d us (%#x -> %#x)", name, i * 10, before, rd(mmcc, off));
			return true;
		}
		IODelay(10);
	}
	LOG("%s NOT on (%#x -> %#x)", name, before, rd(mmcc, off));
	return false;
}

static bool
power_on(void)
{
	bool ok = true;
	ok &= branch_on(MNOC_AHB_CBCR, "mnoc_ahb", true);
	ok &= branch_on(BIMC_SMMU_AHB_CBCR, "bimc_smmu_ahb", true);
	ok &= branch_on(BIMC_SMMU_AXI_CBCR, "bimc_smmu_axi", true);
	if (!ok || !gdsc_on(VENUS_GDSC, "venus_gdsc")) {
		return false;
	}
	static const uint32_t cxcs[] = { VIDEO_CORE_CBCR, VIDEO_AXI_CBCR, VIDEO_SUBCORE0_CBCR };
	for (unsigned i = 0; i < 3; i++) {
		wr(mmcc, cxcs[i], rd(mmcc, cxcs[i]) | (1u << 14) | (1u << 13));        /* RETAIN_MEM | RETAIN_PERIPH */
	}
	IODelay(1);
	uint32_t cfg = 0;
	if (PE_parse_boot_argn("lv_venus_rcg", &cfg, sizeof(cfg)) && cfg != 0) {
		wr(mmcc, VIDEO_CORE_RCG + 4, cfg);
		wr(mmcc, VIDEO_CORE_RCG, rd(mmcc, VIDEO_CORE_RCG) | 1u);           /* UPDATE */
		for (int i = 0; i < 500 && (rd(mmcc, VIDEO_CORE_RCG) & 1u); i++) {
			IODelay(1);
		}
		LOG("core clock root cfg %#x (cmd %#x)", rd(mmcc, VIDEO_CORE_RCG + 4), rd(mmcc, VIDEO_CORE_RCG));
	}
	ok &= branch_on(VIDEO_AHB_CBCR, "video_ahb", true);
	ok &= branch_on(VIDEO_AXI_CBCR, "video_axi", true);
	ok &= branch_on(THROTTLE_AXI_CBCR, "throttle_axi", true);
	ok &= branch_on(VIDEO_CORE_CBCR, "video_core", true);
	if (!ok) {
		return false;
	}
	vb = (volatile uint8_t *)ml_io_map(VENUS_PA, VENUS_SIZE);
	if (vb == NULL) {
		LOG("map of the Venus registers failed");
		return false;
	}
	/* the decode core: its GDSC (Linux: HW_CTRL after on), its clock between POWER_CONTROL 0 and 1 */
	if (!gdsc_on(VENUS_CORE0_GDSC, "core0_gdsc")) {
		return false;
	}
	wr(vb, WRAPPER_VDEC_POWER, 0);
	(void)branch_on(VIDEO_SUBCORE0_CBCR, "subcore0", false);   /* BRANCH_HALT_SKIP */
	wr(vb, WRAPPER_VDEC_POWER, 1);
	uint32_t hwctl = 1;
	PE_parse_boot_argn("lv_venus_hwctl", &hwctl, sizeof(hwctl));
	if (hwctl) {
		wr(mmcc, VENUS_CORE0_GDSC, rd(mmcc, VENUS_CORE0_GDSC) | 2u);       /* HW_CONTROL */
		IODelay(1);
	}
	/*
	 * No Venus register is read before the firmware runs: run vn2 hung the phone right here reading
	 * the wrapper/CPU_CS registers (ARM9 still in reset, TZ-owned). Linux reads them only after CTRL_INIT.
	 */
	mmcc_dump("powered");
	return true;
}

/* ---------------------------------------------------------------- firmware */

static bool
phdr_loadable(const struct vn_phdr *p)
{
	return p->p_type == PT_LOAD && p->p_memsz != 0 && (p->p_flags & MDT_TYPE_MASK) != MDT_TYPE_HASH;
}

/* level 1: the files and their layout only; level >= 3: load and start */
static bool
fw_load(bool load)
{
	int64_t mdt_size = topaz_part_fw_size("image/venus.mdt");
	uint8_t *mdt = NULL, *meta;
	uint64_t meta_pa = 0, st, res = 0;
	uint32_t min_addr = 0xFFFFFFFFu, max_addr = 0, hash_idx = 0xFFFFFFFFu;
	bool relocate = false, ok = false;
	char name[32];

	if (mdt_size <= 0 || mdt_size > 0x10000 || (mdt = (uint8_t *)IOMalloc((vm_size_t)mdt_size)) == NULL ||
	    !topaz_part_fw_read("image/venus.mdt", 0, mdt, (uint64_t)mdt_size)) {
		LOG("image/venus.mdt: not readable (%lld bytes)", mdt_size);
		goto out;
	}
	{
		struct vn_ehdr *eh = (struct vn_ehdr *)mdt;
		if ((uint64_t)mdt_size < sizeof(*eh) || memcmp(eh->e_ident, "\177ELF", 4) != 0 ||
		    eh->e_phoff + (uint64_t)eh->e_phnum * sizeof(struct vn_phdr) > (uint64_t)mdt_size) {
			LOG("venus.mdt: bad ELF header");
			goto out;
		}
		struct vn_phdr *ph = (struct vn_phdr *)(mdt + eh->e_phoff);
		for (uint32_t i = 0; i < eh->e_phnum; i++) {
			if ((ph[i].p_flags & MDT_TYPE_MASK) == MDT_TYPE_HASH) {
				hash_idx = i;
			}
			snprintf(name, sizeof(name), "image/venus.b%02u", i);
			LOG("phdr %u: type %u flags %#x paddr %#x filesz %#x memsz %#x (%s: %lld)", i, ph[i].p_type,
			    ph[i].p_flags, ph[i].p_paddr, ph[i].p_filesz, ph[i].p_memsz, name, topaz_part_fw_size(name));
			if (!phdr_loadable(&ph[i])) {
				continue;
			}
			relocate = relocate || (ph[i].p_flags & MDT_RELOCATABLE) != 0;
			min_addr = MIN(min_addr, ph[i].p_paddr);
			max_addr = MAX(max_addr, ph[i].p_paddr + ph[i].p_memsz);
		}
		LOG("mdt %lld bytes, %u phdrs, hash %u, image %#x..%#x (%u KB), relocatable %u", mdt_size, eh->e_phnum,
		    hash_idx, min_addr, max_addr, (max_addr - min_addr) / 1024, relocate);
		if (hash_idx == 0xFFFFFFFFu || max_addr <= min_addr || max_addr - min_addr > FW_MAX || !relocate) {
			LOG("firmware layout not loadable here (no hash, too big or fixed addresses)");
			goto out;
		}
		if (!load) {
			ok = true;
			goto out;
		}

		uint64_t hsz = eh->e_phoff + (uint64_t)eh->e_phnum * sizeof(struct vn_phdr);
		uint64_t meta_size = hsz + ph[hash_idx].p_filesz;
		meta = (uint8_t *)topaz_pool_alloc(meta_size, &meta_pa);
		if (meta == NULL) {
			LOG("no pool memory for %llu bytes of metadata", meta_size);
			goto out;
		}
		memcpy(meta, mdt, hsz);
		if (ph[hash_idx].p_offset + ph[hash_idx].p_filesz <= (uint64_t)mdt_size) {
			memcpy(meta + hsz, mdt + ph[hash_idx].p_offset, ph[hash_idx].p_filesz);
		} else {
			snprintf(name, sizeof(name), "image/venus.b%02u", hash_idx);
			if (topaz_part_fw_size(name) != (int64_t)ph[hash_idx].p_filesz ||
			    !topaz_part_fw_read(name, 0, meta + hsz, ph[hash_idx].p_filesz)) {
				LOG("%s: hash segment not readable", name);
				goto out;
			}
		}
		__asm__ volatile ("dsb sy" ::: "memory");

		st = scm(SCM_FN(2, 1), 2 | (2u << 6), VENUS_PAS_ID, meta_pa, 0, 0, &res);   /* PIL_INIT_IMAGE */
		LOG("t=%u PAS init_image: %#llx/%#llx (meta %llu bytes at %#llx)", ms(), st, res, meta_size, meta_pa);
		if (st != 0 || res != 0) {
			goto out;
		}
		uint64_t span = ((uint64_t)(max_addr - min_addr) + 0xfff) & ~0xfffull;
		st = scm(SCM_FN(2, 2), 3, VENUS_PAS_ID, fw_pa, span, 0, &res);               /* PIL_MEM_SETUP */
		LOG("PAS mem_setup %#llx + %#llx: %#llx/%#llx", fw_pa, span, st, res);
		if (st != 0 || res != 0) {
			goto shutdown;
		}
		/* the region, write-combined, only while copying (TZ locks it after auth) */
		IOMemoryDescriptor *md = IOMemoryDescriptor::withPhysicalAddress(fw_pa, FW_MAX, kIODirectionInOut);
		IOMemoryMap *map = md != NULL ? md->map(kIOMapWriteCombineCache) : NULL;
		OSSafeReleaseNULL(md);
		if (map == NULL) {
			LOG("cannot map the firmware region");
			goto shutdown;
		}
		uint8_t *region = (uint8_t *)map->getVirtualAddress();
		bool loaded = true;
		bzero(region, (size_t)span);
		for (uint32_t i = 0; i < eh->e_phnum && loaded; i++) {
			if (!phdr_loadable(&ph[i])) {
				continue;
			}
			uint8_t *dst = region + (ph[i].p_paddr - min_addr);
			if (ph[i].p_filesz != 0) {
				snprintf(name, sizeof(name), "image/venus.b%02u", i);
				if (topaz_part_fw_size(name) != (int64_t)ph[i].p_filesz || !topaz_part_fw_read(name, 0, dst, ph[i].p_filesz)) {
					LOG("%s: not readable (%lld of %u bytes)", name, topaz_part_fw_size(name), ph[i].p_filesz);
					loaded = false;
				}
			}
		}
		__asm__ volatile ("dsb sy" ::: "memory");
		map->release();
		if (!loaded) {
			goto shutdown;
		}
		st = scm(SCM_FN(2, 5), 1, VENUS_PAS_ID, 0, 0, 0, &res);                     /* PIL_AUTH_RESET */
		LOG("t=%u PAS auth_and_reset: %#llx/%#llx", ms(), st, res);
		if (st != 0 || res != 0) {
			goto shutdown;
		}
		st = scm(SCM_FN(0x0c, 0x08), 4, 0, 0x79000000u, 0x01000000u, 0x28000000u, &res);   /* MP VIDEO_VAR */
		LOG("video_var (cp 0..0x79000000, nonpixel 0x01000000 + 0x28000000): %#llx/%#llx", st, res);
		if (st != 0 || res != 0) {
			goto shutdown;
		}
		st = scm(SCM_FN(0x01, 0x0a), 2, 1, 0, 0, 0, &res);                         /* set_remote_state resume */
		LOG("t=%u set_remote_state(resume): %#llx/%#llx (an error here is normal on the first start)", ms(), st, res);
		ok = true;
		goto out;
	}
shutdown:
	st = scm(SCM_FN(2, 6), 1, VENUS_PAS_ID, 0, 0, 0, &res);                             /* PIL_SHUTDOWN */
	LOG("PAS shutdown after failure: %#llx/%#llx", st, res);
out:
	if (mdt != NULL) {
		IOFree(mdt, (vm_size_t)mdt_size);
	}
	return ok;
}

/* ---------------------------------------------------------------- MMSS SMMU */

static const uint16_t venus_sids[] = {
	0x400, 0x401, 0x40a, 0x407, 0x40e, 0x40f, 0x408, 0x409, 0x40b, 0x40c, 0x40d, 0x410, 0x421, 0x428,
	0x429, 0x42b, 0x42c, 0x42d, 0x411, 0x431,
};

static bool
smr_match(uint32_t smr, uint32_t sid)
{
	return (smr >> 31) != 0 && ((smr ^ sid) & ~((smr >> 16) & 0x7fff) & 0x7fff) == 0;
}

/* level 1: read and log; level 4: make the Venus streams identity-mapped if they are not passed already */
static bool
smmu_setup(bool program)
{
	if ((rd(mmcc, BIMC_SMMU_GDSC) & 0x80000000u) == 0 || (rd(mmcc, BIMC_SMMU_AHB_CBCR) & 0x80000000u) != 0) {
		LOG("MMSS SMMU unpowered or unclocked (gdsc %#x ahb %#x): not touched", rd(mmcc, BIMC_SMMU_GDSC),
		    rd(mmcc, BIMC_SMMU_AHB_CBCR));
		return false;
	}
	if (msmmu == NULL) {
		msmmu = (volatile uint8_t *)ml_io_map(MSMMU_PA, MSMMU_SIZE);
	}
	if (msmmu == NULL) {
		LOG("SMMU map failed");
		return false;
	}
	uint32_t cr0 = sr(0x0), id0 = sr(0x20), id1 = sr(0x24);
	uint32_t nsmr = id0 & 0xff, ncb = id1 & 0xff;
	uint32_t psize = (id1 & (1u << 31)) ? 0x10000 : 0x1000, npage = 1u << (((id1 >> 28) & 7) + 1);
	LOG("SMMU sCR0 %#x IDR0 %#x IDR1 %#x IDR2 %#x GFSR %#x: %u SMRs, %u CBs, page %#x x%u", cr0, id0, id1,
	    sr(0x28), sr(0x48), nsmr, ncb, psize, npage);
	uint64_t used = 0;
	unsigned matched = 0, free_smr = 0;
	for (uint32_t i = 0; i < nsmr && i < 128; i++) {
		uint32_t smr = sr(0x800 + 4 * i), s2cr = sr(0xc00 + 4 * i);
		if ((smr >> 31) == 0) {
			free_smr++;
			continue;
		}
		if (((s2cr >> 16) & 3) == 0) {
			used |= 1ull << (s2cr & 0x3f);
		}
		bool venus = false;
		for (unsigned k = 0; k < sizeof(venus_sids) / sizeof(venus_sids[0]); k++) {
			venus |= smr_match(smr, venus_sids[k]);
		}
		matched += venus;
		LOG("SMMU SMR%u %#x S2CR %#x%s", i, smr, s2cr, venus ? " (a Venus stream)" : "");
	}
	for (uint32_t c = 0; c < ncb && c < 64; c++) {
		if (used & (1ull << c)) {
			uint32_t cbp = npage * psize + c * psize;
			if (cbp + psize <= MSMMU_SIZE) {
				LOG("SMMU CB%u CBAR %#x SCTLR %#x TTBR0 %#x_%08x FSR %#x", c, sr(0x1000 + 4 * c), sr(cbp),
				    sr(cbp + 0x24), sr(cbp + 0x20), sr(cbp + 0x58));
			}
		}
	}
	LOG("SMMU: %u SMRs free, %u match Venus streams; client bypass %u, unmatched streams %s", free_smr, matched,
	    cr0 & 1, (cr0 & (1u << 10)) ? "fault" : "bypass");
	uint32_t mode = 1;
	PE_parse_boot_argn("lv_venus_smmu", &mode, sizeof(mode));
	if (!program || mode == 0) {
		return true;
	}
	if ((cr0 & 1) || !(cr0 & (1u << 10))) {
		LOG("SMMU: the Venus streams pass untranslated already");
		return true;
	}
	uint32_t cb = ~0u;
	for (uint32_t c = ncb; c-- > 1;) {
		if ((used & (1ull << c)) == 0 && npage * psize + (c + 1) * psize <= MSMMU_SIZE) {
			cb = c;
			break;
		}
	}
	if (cb == ~0u) {
		LOG("SMMU: no free context bank");
		return false;
	}
	uint32_t cbp = npage * psize + cb * psize;
	LOG("SMMU: CB%u identity (SCTLR M=0)", cb);
	sw(cbp + 0x0, 0);                       /* SCTLR off while programming */
	sw(cbp + 0x58, 0xffffffff);             /* FSR clear */
	sw(psize + 0x800 + 4 * cb, 1);          /* CBA2R: AArch64 */
	sw(psize + 0x000 + 4 * cb, 0x0001f000); /* CBAR: S1 bank, S2 bypass, MemAttr WB */
	sw(cbp + 0x0, 0xe0);                    /* SCTLR: CFCFG|CFIE|CFRE, M off */
	/*
	 * vn4: SMR1-18 (sids 0x400..0x42d) were written fine; writing the next (sid 0x411 into SMR19) hung the
	 * phone - the hypervisor's limit on HLOS entries or a stream it keeps. lv_venus_nsid=N: the first N
	 * Venus streams of the DT list (default 18).
	 */
	uint32_t nsid = 18;
	PE_parse_boot_argn("lv_venus_nsid", &nsid, sizeof(nsid));
	unsigned done = 0, want = mode == 2 ? 1 : MIN(nsid, (uint32_t)(sizeof(venus_sids) / sizeof(venus_sids[0])));
	for (unsigned k = 0; k < want; k++) {
		uint32_t sid = venus_sids[k], val = mode == 2 ? ((1u << 31) | (0x3fu << 16) | 0x400) : ((1u << 31) | sid);
		uint32_t slot = ~0u;
		for (uint32_t i = 0; i < nsmr && i < 128; i++) {
			uint32_t smr = sr(0x800 + 4 * i);
			if (smr_match(smr, sid)) {
				slot = ~1u;                     /* passed somewhere already: leave it */
				break;
			}
			if ((smr >> 31) == 0 && slot == ~0u) {
				slot = i;
			}
		}
		if (slot == ~1u) {
			continue;
		}
		if (slot == ~0u) {
			LOG("SMMU: no free SMR for sid %#x", sid);
			break;
		}
		LOG("SMMU: SMR%u = %#x -> CB%u", slot, val, cb);
		sw(0xc00 + 4 * slot, cb);               /* S2CR: translate, this bank */
		sw(0x800 + 4 * slot, val);              /* SMR valid last */
		if ((sr(0x800 + 4 * slot) >> 31) != 0) {
			done++;
		}
	}
	sw(0x70, 0);                            /* sTLBGSYNC */
	for (int i = 0; i < 100000 && (sr(0x74) & 1); i++) {
		IODelay(1);
	}
	LOG("SMMU: %u stream entries written and valid", done);
	IOSleep(500);
	return done > 0;
}

/* ---------------------------------------------------------------- HFI */

struct qhdr {
	uint32_t status, start_addr, type, q_size, pkt_size, pkt_drop_cnt, rx_wm, tx_wm, rx_req, tx_req,
	    rx_irq_status, tx_irq_status, read_idx, write_idx;
};

static volatile struct qhdr *
qh(unsigned q)
{
	return (volatile struct qhdr *)(uc + 24 + 56 * q);
}

static volatile uint8_t *
qring(unsigned q)
{
	return uc + QTBL_SIZE + (uint64_t)Q_SIZE * q;
}

static bool
cmd_write(const uint32_t *pkt)
{
	volatile struct qhdr *h = qh(0);
	uint32_t dw = pkt[0] / 4, rdi = h->read_idx, wri = h->write_idx, qs = h->q_size;
	uint32_t space = wri >= rdi ? qs - (wri - rdi) : rdi - wri;
	if (dw == 0 || space <= dw) {
		LOG("cmd queue full (rd %u wr %u)", rdi, wri);
		return false;
	}
	volatile uint32_t *ring = (volatile uint32_t *)qring(0);
	for (uint32_t i = 0; i < dw; i++) {
		ring[(wri + i) % qs] = pkt[i];
	}
	__asm__ volatile ("dsb sy" ::: "memory");
	h->write_idx = (wri + dw) % qs;
	__asm__ volatile ("dsb sy" ::: "memory");
	if (h->rx_req) {
		wr(vb, CPU_IC_SOFTINT, 1u << 15);
	}
	return true;
}

/* one packet from queue q (1 msg, 2 dbg) into buf (dwords), or 0 */
static uint32_t
q_read(unsigned q, uint32_t *buf, uint32_t max_dw)
{
	volatile struct qhdr *h = qh(q);
	uint32_t rdi = h->read_idx, wri = h->write_idx, qs = h->q_size;
	if (rdi == wri || qs == 0 || rdi >= qs) {
		h->rx_req = q == 1 ? 1 : 0;
		return 0;
	}
	volatile uint32_t *ring = (volatile uint32_t *)qring(q);
	uint32_t dw = ring[rdi] / 4;
	if (dw == 0 || dw > max_dw) {
		LOG("queue %u: bad packet size %u at %u: dropped to %u", q, ring[rdi], rdi, wri);
		h->read_idx = wri;
		return 0;
	}
	for (uint32_t i = 0; i < dw; i++) {
		buf[i] = ring[(rdi + i) % qs];
	}
	__asm__ volatile ("dsb sy" ::: "memory");
	h->read_idx = (rdi + dw) % qs;
	h->rx_req = h->read_idx == h->write_idx && q == 1 ? 1 : 0;
	__asm__ volatile ("dsb sy" ::: "memory");
	return dw;
}

static void
log_text(const char *what, const uint8_t *p, uint32_t n)
{
	char s[200];
	uint32_t k = 0;
	for (uint32_t i = 0; i < n && k + 1 < sizeof(s); i++) {
		char c = (char)p[i];
		if (c == 0) {
			break;
		}
		s[k++] = (c >= 32 && c < 127) ? c : ' ';
	}
	s[k] = 0;
	LOG("%s: %s", what, s);
}

static uint32_t pkt[3072];
static bool got_init, got_version;

static void
drain(void)
{
	uint32_t st = rd(vb, WRAPPER_INTR_STATUS);
	if (st != 0) {
		wr(vb, CPU_CS_A2HSOFTINTCLR, 1);
		wr(vb, WRAPPER_INTR_CLEAR, st);
		if (st & (1u << 4)) {
			LOG("t=%u WATCHDOG interrupt (status %#x)", ms(), st);
		}
	}
	for (int n = 0; n < 64; n++) {
		uint32_t dw = q_read(2, pkt, sizeof(pkt) / 4);
		if (dw == 0) {
			break;
		}
		if (pkt[1] == 0x20004 && dw > 6) {      /* SYS_DEBUG: type, size, ts hi/lo, text */
			log_text("fw", (const uint8_t *)&pkt[6], (dw - 6) * 4);
		} else {
			LOG("dbg queue packet %#x (%u bytes)", pkt[1], pkt[0]);
		}
	}
	for (int n = 0; n < 64; n++) {
		uint32_t dw = q_read(1, pkt, sizeof(pkt) / 4);
		if (dw == 0) {
			break;
		}
		switch (pkt[1]) {
		case 0x20001:                           /* SYS_INIT done: error, num properties, data */
			got_init = true;
			LOG("t=%u SYS_INIT done: error %#x, %u properties, %u bytes", ms(), pkt[2], pkt[3], pkt[0]);
			for (uint32_t i = 4; i < dw && i < 4 + 48; i += 8) {
				LOG("  init data[%u]: %08x %08x %08x %08x %08x %08x %08x %08x", i - 4, pkt[i], pkt[i + 1], pkt[i + 2],
				    pkt[i + 3], pkt[i + 4], pkt[i + 5], pkt[i + 6], pkt[i + 7]);
			}
			break;
		case 0x2000a:                           /* SYS_PROPERTY_INFO: num, property, value */
			got_version = got_version || pkt[3] == 0x6;
			if (pkt[3] == 0x6 && dw > 4) {
				log_text("firmware version", (const uint8_t *)&pkt[4], (dw - 4) * 4);
			} else {
				LOG("property info %#x (%u bytes)", pkt[3], pkt[0]);
			}
			break;
		case 0x20004:
			if (dw > 6) {
				log_text("fw (msg queue)", (const uint8_t *)&pkt[6], (dw - 6) * 4);
			}
			break;
		case 0x21001:                           /* EVENT_NOTIFY: event id, data 1, data 2 */
			LOG("t=%u EVENT %#x data %#x %#x (%u bytes)", ms(), pkt[3], pkt[4], pkt[5], pkt[0]);
			break;
		default:
			LOG("t=%u message %#x (%u bytes): %08x %08x %08x %08x", ms(), pkt[1], pkt[0], pkt[2], pkt[3], pkt[4], pkt[5]);
			break;
		}
	}
}

static void
sfr_log(void)
{
	volatile uint32_t *sfr = (volatile uint32_t *)(uc + SFR_OFF);
	uint8_t text[160];
	for (unsigned i = 0; i < sizeof(text); i++) {
		text[i] = ((volatile uint8_t *)(sfr + 1))[i];
	}
	text[sizeof(text) - 1] = 0;
	if (text[0] != 0) {
		log_text("SFR", text, sizeof(text));
	}
}

static bool
hfi_start(void)
{
	if (mem_pa == 0) {
		/*
		 * vn5b: the firmware refused a 4 KB aligned UC region (boot status 4, 0x9614a000); Linux's IOVAs
		 * for it are aligned to their size order. lv_venus_ucalign (default 1 MB).
		 */
		uint64_t align = 0x100000, pa = 0;
		PE_parse_boot_argn("lv_venus_ucalign", &align, sizeof(align));
		uint8_t *va = (uint8_t *)topaz_pool_alloc(UC_SIZE + align, &pa);     /* Normal NC, zeroed */
		if (va != NULL) {
			mem_pa = (pa + align - 1) & ~(align - 1);
			uc = (volatile uint8_t *)(va + (mem_pa - pa));
		}
		LOG("t=%u HFI region from the modem pool: %#llx (aligned %#llx)", ms(), mem_pa, align);
	} else {
		LOG("t=%u HFI region %#llx: map", ms(), mem_pa);
		IOSleep(300);
		uc = (volatile uint8_t *)ml_io_map_wcomb(mem_pa, UC_SIZE);
		LOG("t=%u HFI region mapped at %p; zeroing", ms(), uc);
		IOSleep(300);
		for (uint32_t i = 0; uc != NULL && i < UC_SIZE; i += 4) {
			*(volatile uint32_t *)(uc + i) = 0;
		}
	}
	if (uc == NULL) {
		LOG("no HFI region");
		return false;
	}
	volatile uint32_t *tbl = (volatile uint32_t *)uc;
	tbl[0] = 0;                             /* version */
	tbl[1] = QTBL_SIZE;
	tbl[2] = 24;                            /* qhdr0 offset */
	tbl[3] = 56;                            /* qhdr size */
	tbl[4] = 3;
	tbl[5] = 3;
	for (unsigned q = 0; q < 3; q++) {
		volatile struct qhdr *h = qh(q);
		h->status = 1;
		h->start_addr = (uint32_t)(mem_pa + QTBL_SIZE + (uint64_t)Q_SIZE * q);
		h->type = 0x01010000u | q;
		h->q_size = Q_SIZE / 4;
		h->rx_wm = 1;
		h->tx_wm = 1;
		h->rx_req = q == 2 ? 0 : 1;
	}
	*(volatile uint32_t *)(uc + SFR_OFF) = 0x1000;  /* sfr->buf_size */
	__asm__ volatile ("dsb sy" ::: "memory");

	LOG("t=%u HFI region ready; VBIF presets", ms());
	IOSleep(500);
	wr(vb, 0x80010, 0x001f001f);            /* VBIF presets (DT qcom,reg-presets) */
	wr(vb, 0x80018, 0x00000156);
	wr(vb, 0x8001c, 0x00000156);
	wr(vb, CPU_CS_UC_ADDR, (uint32_t)mem_pa);
	wr(vb, CPU_CS_UC_SIZE, UC_SIZE);
	wr(vb, CPU_CS_ARG2, (uint32_t)mem_pa);
	wr(vb, CPU_CS_ARG1, 1);
	wr(vb, CPU_CS_SFR_ADDR, (uint32_t)(mem_pa + SFR_OFF));
	wr(vb, WRAPPER_INTR_MASK, 0x8);         /* mask only the vcodec interrupt */
	LOG("t=%u CTRL_INIT (UC region %#llx + %#x)", ms(), mem_pa, UC_SIZE);
	IOSleep(500);
	wr(vb, CPU_CS_CTRL_INIT, 1);
	uint32_t st = 0;
	int n;
	for (n = 0; n < 200 && st == 0; n++) {
		IOSleep(1);
		st = rd(vb, CPU_CS_ARG0);
	}
	LOG("t=%u boot status %#x after %d ms%s; hw version %#x cpu status %#x intr %#x", ms(), st, n,
	    (st & 0xfe) == 4 ? " (UC region refused)" : st == 0 ? " (NO ANSWER)" : "", rd(vb, WRAPPER_HW_VERSION),
	    rd(vb, WRAPPER_CPU_STATUS), rd(vb, WRAPPER_INTR_STATUS));
	if (st == 0 || (st & 0xfe) == 4) {
		sfr_log();
		return false;
	}

	uint32_t dbg = 0x3f;
	PE_parse_boot_argn("lv_venus_dbg", &dbg, sizeof(dbg));
	const uint32_t sys_init[] = { 12, 0x10001, 1 };                         /* arch OX */
	const uint32_t sys_dbg[] = { 24, 0x10005, 1, 0x1, dbg, 1 };             /* DEBUG_CONFIG, queue mode */
	const uint32_t sys_ver[] = { 16, 0x10006, 1, 0x6 };                     /* IMAGE_VERSION */
	LOG("t=%u SYS_INIT", ms());
	IOSleep(500);
	cmd_write(sys_init);
	for (n = 0; n < 1000 && !got_init; n++) {
		IOSleep(2);
		drain();
	}
	if (!got_init) {
		LOG("t=%u no SYS_INIT answer (cmd rd %u wr %u, msg rd %u wr %u, arg0 %#x)", ms(), qh(0)->read_idx,
		    qh(0)->write_idx, qh(1)->read_idx, qh(1)->write_idx, rd(vb, CPU_CS_ARG0));
		sfr_log();
		return false;
	}
	cmd_write(sys_dbg);
	cmd_write(sys_ver);
	for (n = 0; n < 1000; n++) {
		IOSleep(2);
		drain();
		if (got_version && n > 100) {
			break;
		}
	}
	LOG("t=%u HFI up: %s", ms(), got_version ? "VENUS READY" : "no version answer");
	sfr_log();
	return got_version;
}

/* ---------------------------------------------------------------- start */

static void
venus_thread(void *arg __unused, wait_result_t wr_ __unused)
{
	uint32_t level = (uint32_t)(uintptr_t)arg;
	t0 = mach_absolute_time();
	PE_parse_boot_argn("lv_venus_fw", &fw_pa, sizeof(fw_pa));
	PE_parse_boot_argn("lv_venus_mem", &mem_pa, sizeof(mem_pa));
	mmcc = (volatile uint8_t *)ml_io_map(MMCC_PA, 0x10000);
	if (mmcc == NULL) {
		LOG("map of MMCC failed");
		return;
	}
	LOG("level %u, firmware region %#llx, HFI region %#llx", level, fw_pa, mem_pa);
	mmcc_dump("before");
	(void)fw_load(false);
	(void)smmu_setup(false);
	if (level < 2) {
		return;
	}
	if (!power_on()) {
		LOG("power on failed");
		return;
	}
	if (level < 3) {
		return;
	}
	if (!fw_load(true)) {
		LOG("firmware not started");
		return;
	}
	if (level < 4) {
		return;
	}
	LOG("t=%u SMMU next", ms());
	IOSleep(500);
	if (!smmu_setup(true)) {
		LOG("SMMU not ready for Venus: HFI not started");
		return;
	}
	LOG("t=%u SMMU done; idle 3 s", ms());
	IOSleep(3000);
	LOG("t=%u still alive after the SMMU", ms());
	if (level < 5) {
		return;
	}
	IOSleep(500);
	(void)hfi_start();
}

extern "C" void
lv_venus_start(void)
{
	uint32_t level = 0;
	PE_parse_boot_argn("lv_venus", &level, sizeof(level));
	if (level == 0) {
		return;
	}
	thread_t t;
	if (kernel_thread_start(venus_thread, (void *)(uintptr_t)level, &t) == KERN_SUCCESS) {
		thread_set_thread_name(t, "lavender_venus");
		thread_deallocate(t);
	}
}
''')

patch(f'{tree}/iokit/conf/files.arm64', '''iokit/Kernel/arm/LavenderThermal.cpp                             optional iokitcpp
''', '''iokit/Kernel/arm/LavenderThermal.cpp                             optional iokitcpp
iokit/Kernel/arm/LavenderVenus.cpp                               optional iokitcpp
''')
tm = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
patch(tm, '''			lv_audio_start();                       /* LavenderAudio.cpp (audio=1) */
''', '''			lv_audio_start();                       /* LavenderAudio.cpp (audio=1) */
			lv_venus_start();                       /* LavenderVenus.cpp (lv_venus=N) */
''')
patch(tm, '''extern "C" void lv_thermal_start(void);
''', '''extern "C" void lv_thermal_start(void);
extern "C" void lv_venus_start(void);
''')
print('ok')
