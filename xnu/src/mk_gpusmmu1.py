"""lavender: GPU addresses through the SMMU, first step (patch 1191, boot-arg gpu_identity=0; default unchanged).

Target (user, 2026-11-29, docs/PLAN.md): iOS and the GPU share RAM by load; the GPU maps scattered pages
through its SMMU as KGSL and Apple's DART do, instead of the fixed identity-mapped pool.

gpu_identity=0 hung at "allocating ring" before: the lavender bring-up (TopazRpm.cpp lavender_gpu_smmu)
only ever set context bank 0 to pass-through (SCTLR 0xe0), and the base's smmu_setup() that builds the
level-1 table and turns translation on is never called - the first mmu_map() wrote through l1.va = NULL.

Now, with gpu_identity=0, after the bring-up: the level-1 table (from the GPU pool: low RAM, as page
walks must be), CB0 TTBR0 / TCR (T0SZ 32: a 4 GB GPU VA space, 4 KB granule, non-cacheable walks,
EPD1) / TCR2 (36-bit output) / MAIR0 (attr 0 Normal non-cacheable), TLB invalidate, then SCTLR 0x67
(M, TRE, AFE, CFRE, CFIE: a fault ends the access with an abort, no stall). Every SMMU access goes
through TopazRpm's single ldr/str helpers (the hypervisor emulates the SMMU; compiler-made accesses
hung the phone: memory note), so tlb_flush() and smmu_fault() use them too, and smmu_fault() clears
CB0 FSR after reporting. Each step is logged first ("LVSMMU xlat: ...").

What this does not do yet: the buffers. RedwoodGPU's non-identity path already gives page-wise IOKit
memory (iOS's RAM) mapped page by page; whether the GPU reaches pages above 4 GiB through the SMMU is
the first thing the test shows (the base's note says its walks and fetches did not on another SoC).

usage: python mk_gpusmmu1.py XNU_TREE   (after mk_shotunstick.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rpm = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(rpm, '''extern "C" uint32_t
lavender_smmu_gr_read(uint32_t off)
{
	return lv_smmu ? sr(off) : 0;
}
''', '''extern "C" uint32_t
lavender_smmu_gr_read(uint32_t off)
{
	return lv_smmu ? sr(off) : 0;
}

/* lavender (mk_gpusmmu1.py): a single str to the GPU SMMU (context bank or global), as the hypervisor wants */
extern "C" void
lavender_smmu_write(uint32_t off, uint32_t v)
{
	if (lv_smmu) {
		sw(off, v);
	}
}
''')

adr = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
patch(adr, '''extern "C" uint32_t lavender_smmu_gr_read(uint32_t off);
''', '''extern "C" uint32_t lavender_smmu_gr_read(uint32_t off);
extern "C" void lavender_smmu_write(uint32_t off, uint32_t v);         /* TopazRpm.cpp (mk_gpusmmu1.py) */
''')
patch(adr, '''static void
tlb_flush(void)
{
	__asm__ volatile ("dsb sy" ::: "memory");
	wr(smmu, SMMU_CB0 + 0x618, 0);                  /* CB_TLBIALL */
	wr(smmu, SMMU_CB0 + 0x7F0, 0);                  /* CB_TLBSYNC */
	poll(smmu, SMMU_CB0 + 0x7F4, 1, 0, 1000);
}''', '''static void
tlb_flush(void)
{
	__asm__ volatile ("dsb sy" ::: "memory");
	lavender_smmu_write(SMMU_CB0 + 0x618, 0);       /* CB_TLBIALL (single str: mk_gpusmmu1.py) */
	lavender_smmu_write(SMMU_CB0 + 0x7F0, 0);       /* CB_TLBSYNC */
	for (int i = 0; i < 1000 && (lavender_smmu_gr_read(SMMU_CB0 + 0x7F4) & 1); i++) {
		IODelay(1);
	}
}''')
patch(adr, '''	IOLog("TopazGPU: [%s] SMMU gfsr %08x CB0 FSR %08x FAR %08x%08x FSYNR0 %08x\\n", tag, lavender_smmu_gr_read(0x48),
	    rd(smmu, SMMU_CB0 + 0x58), rd(smmu, SMMU_CB0 + 0x64), rd(smmu, SMMU_CB0 + 0x60), rd(smmu, SMMU_CB0 + 0x68));
}''', '''	uint32_t fsr = lavender_smmu_gr_read(SMMU_CB0 + 0x58);
	IOLog("TopazGPU: [%s] SMMU gfsr %08x CB0 FSR %08x FAR %08x%08x FSYNR0 %08x\\n", tag, lavender_smmu_gr_read(0x48),
	    fsr, lavender_smmu_gr_read(SMMU_CB0 + 0x64), lavender_smmu_gr_read(SMMU_CB0 + 0x60),
	    lavender_smmu_gr_read(SMMU_CB0 + 0x68));
	if (fsr != 0) {
		lavender_smmu_write(SMMU_CB0 + 0x58, fsr);  /* (write back to clear: the next fault is reported again) */
	}
}

/*
 * lavender (mk_gpusmmu1.py): gpu_identity=0 - CB0 translates through our tables. The bring-up left CB0
 * as AArch64 S1 (CBA2R0 / CBAR0) in pass-through with SID 0 matched; only the tables and SCTLR.M change.
 */
static bool
smmu_translate(void)
{
	if (l1.va == NULL && !table_alloc(&l1)) {
		IOLog("LVSMMU xlat: no level-1 table\\n");
		return false;
	}
	IOLog("LVSMMU xlat: L1 at %#llx, CB0 SCTLR off\\n", l1.pa);
	lavender_smmu_write(SMMU_CB0 + 0x000, 0);       /* SCTLR off while programming */
	lavender_smmu_write(SMMU_CB0 + 0x058, 0xFFFFFFFF);     /* FSR clear */
	IOLog("LVSMMU xlat: TTBR0 TCR TCR2 MAIR\\n");
	lavender_smmu_write(SMMU_CB0 + 0x020, (uint32_t)l1.pa);
	lavender_smmu_write(SMMU_CB0 + 0x024, (uint32_t)(l1.pa >> 32));
	lavender_smmu_write(SMMU_CB0 + 0x030, 32 | (1u << 23));       /* TCR: T0SZ 32, 4 KB, NC walks, EPD1 */
	/*
	 * TCR2: PASize 36 bits, SEP 7 = upstream (no sign extension at a fixed bit), as Linux's arm-smmu.
	 * With SEP 0 (run sx1) bit 31 was the sign bit: every GPU address from 0x80000000 up went to the
	 * disabled TTBR1 half - translation fault at the PFP microcode, 0xf0009000.
	 */
	lavender_smmu_write(SMMU_CB0 + 0x010, 1 | (7u << 15));
	lavender_smmu_write(SMMU_CB0 + 0x038, 0x44);    /* MAIR0: attr0 Normal non-cacheable */
	lavender_smmu_write(SMMU_CB0 + 0x03C, 0);
	tlb_flush();
	IOLog("LVSMMU xlat: SCTLR 0x67 (translate)\\n");
	lavender_smmu_write(SMMU_CB0 + 0x000, 0x67);    /* M TRE AFE CFRE CFIE */
	smmu_on = true;
	IOLog("LVSMMU xlat: on: SCTLR %08x TTBR0 %08x%08x TCR %08x TCR2 %08x FSR %08x\\n",
	    lavender_smmu_gr_read(SMMU_CB0 + 0x000), lavender_smmu_gr_read(SMMU_CB0 + 0x024),
	    lavender_smmu_gr_read(SMMU_CB0 + 0x020), lavender_smmu_gr_read(SMMU_CB0 + 0x030),
	    lavender_smmu_gr_read(SMMU_CB0 + 0x010), lavender_smmu_gr_read(SMMU_CB0 + 0x058));
	return true;
}''')
patch(adr, '''	IOLog("TopazGPU: powered: RBBM_STATUS %08x\\n", gpu_rd(0x4f5));
	return cp_start();''', '''	IOLog("TopazGPU: powered: RBBM_STATUS %08x\\n", gpu_rd(0x4f5));
	if (!gpu_identity && !smmu_translate()) {       /* lavender (mk_gpusmmu1.py) */
		return false;
	}
	return cp_start();''')
patch(adr, '''		IOLog("TopazGPU: CP buffers failed\\n");
		return false;
	}
''', '''		IOLog("TopazGPU: CP buffers failed\\n");
		return false;
	}
	if (tables_dirty) {                             /* lavender (mk_gpusmmu1.py): the CP's own buffers just mapped */
		tables_dirty = false;
		tlb_flush();
	}
''')
print('ok')
