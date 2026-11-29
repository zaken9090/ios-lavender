"""lavender: mixed granule phase B - CPUs that run on the 4 KiB kernel mirror, kernel threads only (patch 1208,
docs/MIXED-GRANULE.md 6.2-6.6, 7; TOPAZ_MIXED build = 1207; boot-args lv_mix=2, lv_mix_4k_cpus, ...).

Everything here is compiled only with TOPAZ_MIXED (1207) and does nothing unless lv_mix=2. lv_mix=1 is phase A
(1206: the mirror is built, kept in step and verified, nobody uses it); lv_mix=0 is off.

How a CPU enters 4 KiB mode (cold start, never a live switch):
  cpu_start() (thread context, before PE_cpu_start / PSCI CPU_ON) calls pmap_shadow_cpu_prepare(cpu). For a CPU
  in lv_mix_4k_cpus it waits (up to 10 s) for the mirror thread to finish the first build, then fills
  lv_mix_boot {mask, tcr, ttbr0, ttbr1} and cleans it to PoC: tcr = sysreg_restore.tcr_el1 with TG0 = TG1 =
  4 KiB (T0SZ / T1SZ 17 kept: a 4-level walk from L0), ttbr0 = a 4 KiB V=P table (L0 -> L1 -> L2, two 2 MiB
  blocks around start_cpu_paddr: only the instructions between the MMU going on and the jump to the KVA run
  through it), ttbr1 = the mirror's L0. It also sets lv_mix_4k_active (kernel TLB flushes go 4 KiB-wise from
  now on) and the CPU's cluster in lv_mix_4k_psets (scheduling gate). If the mirror is not ready in 10 s the
  CPU starts in 16 KiB mode as always (logged).
  start.s common_start, MMU still off: if x21 (cpu data) != 0 and the CPU number's bit is set in
  lv_mix_boot.mask, TCR / TTBR0 / TTBR1 come from lv_mix_boot instead of sysreg_restore / the bootstrap tables /
  cpu_ttep. The same path serves every later reset of that CPU (resume from idle or sleep). The boot CPU's
  first start (x21 == 0) never looks. arm_init_cpu() then clears TTBR0 to the invalid table as always (all
  zero: an empty table in either granule) and records TCR / TTBR1 for the log line.

Translation regime on such a CPU: TTBR0 only ever holds the invalid table. Guards:
  pmap_switch_user_ttb: a user pmap on a 4 KiB CPU is replaced by the kernel pmap (TTBR0 stays invalid), the
    event is counted (net) and an urgent preemption is requested so the thread leaves (Edge then places it
    on P through the gate below);
  vm_map_switch to a user map on a 4 KiB CPU: the kernel thread first moves to P (soft cluster binding to P,
    thread_block), the binding is dropped when it switches back to the kernel map (moves);
  a kernel-VA translation fault on a 4 KiB CPU first tries to bring the mirror up to date for that 32 MiB
    (pool tables only, no blocking) and retries (repairs); at most 3 times per address, then the normal path.
TLB: with lv_mix_4k_active, flush_mmu_tlb_region_asid_async for kernel_pmap issues one TLBI per 4 KiB (the
  16 KiB range rounded out) and counts 4 KiB steps against the 256 threshold; lv_mix_tlbi=1 makes every such
  flush a full flush. The mirror itself does break-before-make (zero, DSB, full TLBI, write) when an entry
  changes its output address or type, and a full flush after every resync pass.
Scheduling gate (lv_mix_4k_psets: clusters holding a 4 KiB CPU; only threads with thread->map == kernel_map):
  sched_edge_migrate_candidate (hard-bound branch and the availability check: a blocked cluster counts as
  unavailable, so the alternative search picks P), sched_edge_thread_eligible_for_pset,
  sched_edge_thread_avoid_processor (a thread that is on such a CPU anyway leaves at the next check),
  sched_edge_steal_thread (the stolen candidate is looked at before it is removed), sched_edge_processor_idle
  (no foreign-runnable pull into such a cluster). RT spill / RT steal stay within a pset node (P and E are
  separate nodes on AMP). lv_mix_kpref: 1 (default) kernel-map threads in the DF / UT / BG buckets prefer the
  4 KiB cluster, 2 every non-realtime kernel-map thread, 0 none.
Self-check: every lv_mix_verify s, after the phase-A compare, the mirror thread binds itself to each 4 KiB CPU
  and runs AT S1E1R on lv_mix_at (default 64) kernel VAs - fixed objects (data, text, stack, thread, cpu data,
  pmap, hash, mirror root), physmap pages and random valid leaves of the mirrored tables - and compares PAR
  with a software walk of the primary (a difference is re-checked after 50 us). Otherwise the thread stays
  bound to cpu0, so its own table writes never run on a 4 KiB CPU.

Log:
  LVMIX mix: lv_mix 2, 4K cpus 0x8, tlbi T, kpref K, at N, root 0x.. vp 0x..
  LVMIX cpu3 starts on the 4 KiB mirror: tcr 0x.. ttbr0 0x.. ttbr1 0x..       (cpu_start, before CPU_ON)
  LVMIX cpu3 tcr 0x.. ttbr1 0x.. ttbr0 0x.. gran 4K (start 1)                   (read on cpu3 itself)
  LVMIX at: n N bad B cpu3 (first va 0x.. hw 0x.. sw 0x..)
  LVMIX mix: repairs R net N moves M kfail F                                    (with every verify)

boot-args (all only with lv_mix=2): lv_mix_4k_cpus (mask of CPU numbers, default 0 = none), lv_mix_tlbi (0),
lv_mix_kpref (1), lv_mix_at (64, max 256).

usage: python3 mk_mixcore.py XNU_TREE   (after mk_mixmirror.py and mk_mixbuild.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


# ---------------------------------------------------------------- pmap_shadow.c (from 1206)
ps = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(ps, '''#include <pexpert/pexpert.h>

#if __ARM_16K_PG__
''', '''#include <pexpert/pexpert.h>
#if defined(TOPAZ_MIXED)
#include <arm/caches_internal.h>
#include <arm/cpu_data_internal.h>
#include <kern/ast.h>
#include <kern/processor.h>
#include <vm/vm_kern.h>
#endif

#if __ARM_16K_PG__
''')
patch(ps, '''	uint32_t slice[LVM_SLICES];     /* mirror L3 tables, PA >> 12; fixed once the slot is published */
};
''', '''	uint32_t slice[LVM_SLICES];     /* mirror L3 tables, PA >> 12; fixed once the slot is published */
	uint64_t va;                    /* the 32 MiB the primary table maps (mk_mixcore.py: AT self-check) */
};
''')
patch(ps, '''static lck_spin_t lvm_stripe[LVM_STRIPES];
''', '''static lck_spin_t lvm_stripe[LVM_STRIPES];
#if defined(TOPAZ_MIXED)
uint32_t lv_mix_4k_active;              /* lavender (mk_mixcore.py): a CPU may walk the mirror */
static pmap_paddr_t lvm_root_pa;
#endif
''')
patch(ps, '''lvm_insert(vm_offset_t tbl, const uint32_t *slice)
''', '''lvm_insert(vm_offset_t tbl, vm_map_address_t va, const uint32_t *slice)
''')
patch(ps, '''		t->live = 0;
		os_atomic_store(&t->key, (uint64_t)tbl, release);
''', '''		t->live = 0;
		t->va = va;
		os_atomic_store(&t->key, (uint64_t)tbl, release);
''')
patch(ps, '''static void
lvm_fill(const struct lvm_tbl *t, const pt_entry_t *pt)
{
''', '''static void
lvm_fill(const struct lvm_tbl *t, const pt_entry_t *pt)
{
#if defined(TOPAZ_MIXED)
	/* a CPU on the mirror may hold an entry whose output address changes: break before make */
	if (os_atomic_load(&lv_mix_4k_active, relaxed)) {
		bool bbm = false;
		for (uint32_t i = 0; i < LVM_P_N; i++) {
			pt_entry_t p = lvm_rd(&pt[i]);
			tt_entry_t *m = lvm_kva((pmap_paddr_t)t->slice[i / LVM_PER_SLICE] << 12) + (i % LVM_PER_SLICE) * 4;
			for (uint32_t n = 0; n < 4; n++) {
				tt_entry_t o = lvm_rd(&m[n]), v = lvm_leaf(p, n);
				if ((o & ARM_PTE_TYPE_VALID) == ARM_PTE_TYPE_VALID && (v & ARM_PTE_TYPE_VALID) == ARM_PTE_TYPE_VALID &&
				    ((o ^ v) & LVM_OA_ALL) != 0) {
					m[n] = 0;
					bbm = true;
				}
			}
		}
		if (bbm) {
			__builtin_arm_dsb(DSB_ISH);
			flush_mmu_tlb();
		}
	}
#endif
''')
patch(ps, '''lvm_table(vm_offset_t tbl)
{''', '''lvm_table(vm_offset_t tbl, vm_map_address_t va)
{''')
patch(ps, '''			t = lvm_insert(tbl, sl);
''', '''			t = lvm_insert(tbl, va, sl);
''')
patch(ps, '''		uint32_t idx = (uint32_t)((va >> 21) & 0x1ff);
		for (uint32_t n = 0; n < LVM_SLICES; n++) {
			m[idx + n] = lvm_l2e(e, t, n);
		}
''', '''		uint32_t idx = (uint32_t)((va >> 21) & 0x1ff);
#if defined(TOPAZ_MIXED)
		/* valid -> valid with another address or type: break before make for the CPUs on the mirror */
		if (os_atomic_load(&lv_mix_4k_active, relaxed)) {
			bool bbm = false;
			for (uint32_t n = 0; n < LVM_SLICES; n++) {
				tt_entry_t o = lvm_rd(&m[idx + n]), v = lvm_l2e(e, t, n);
				if ((o & ARM_TTE_VALID) && (v & ARM_TTE_VALID) && ((o ^ v) & (LVM_OA_ALL | ARM_TTE_TYPE_MASK)) != 0) {
					m[idx + n] = 0;
					bbm = true;
				}
			}
			if (bbm) {
				__builtin_arm_dsb(DSB_ISH);
				flush_mmu_tlb();
			}
		}
#endif
		for (uint32_t n = 0; n < LVM_SLICES; n++) {
			m[idx + n] = lvm_l2e(e, t, n);
		}
''')
patch(ps, '''			(void)lvm_table(phystokv(e & ARM_TTE_TABLE_MASK));
			os_atomic_dec(&lvm_building, release);
''', '''			(void)lvm_table(phystokv(e & ARM_TTE_TABLE_MASK), va & ~(LVM_L2_SIZE - 1));
			os_atomic_dec(&lvm_building, release);
''')
patch(ps, '''			if (LVM_IS_TABLE(e)) {
				(void)lvm_table(phystokv(e & ARM_TTE_TABLE_MASK));
			}
			lvm_link(base + (uint64_t)i2 * LVM_L2_SIZE, &l2[i2], l1e);
		}
	}
	os_atomic_dec(&lvm_building, release);
}
''', '''			if (LVM_IS_TABLE(e)) {
				(void)lvm_table(phystokv(e & ARM_TTE_TABLE_MASK), base + (uint64_t)i2 * LVM_L2_SIZE);
			}
			lvm_link(base + (uint64_t)i2 * LVM_L2_SIZE, &l2[i2], l1e);
		}
	}
	os_atomic_dec(&lvm_building, release);
#if defined(TOPAZ_MIXED)
	if (os_atomic_load(&lv_mix_4k_active, relaxed)) {
		flush_mmu_tlb();        /* entries a pass changed (missed static stores) may sit in a 4 KiB CPU's TLB */
	}
#endif
}
''')

PHASE_B = r'''#if defined(TOPAZ_MIXED)
/*
 * lavender (mk_mixcore.py): phase B (docs/MIXED-GRANULE.md 6.4-6.6, 7). lv_mix=2: the CPUs in lv_mix_4k_cpus
 * start (start.s common_start) with TCR TG0 = TG1 = 4 KiB and TTBR1 = the mirror's L0, and run kernel-map
 * threads only.
 */
#define LVM_NOPA        (~(pmap_paddr_t)0)

/* read by a starting CPU with the MMU off (start.s): cleaned to PoC after every change */
struct lv_mix_boot_s {
	uint64_t mask;          /* CPU numbers that start on the mirror */
	uint64_t tcr;           /* sysreg_restore.tcr_el1 with TG0 = TG1 = 4 KiB */
	uint64_t ttbr0;         /* 4 KiB V=P table of the start code */
	uint64_t ttbr1;         /* mirror L0 */
};
_Static_assert(__builtin_offsetof(struct lv_mix_boot_s, mask) == 0 && __builtin_offsetof(struct lv_mix_boot_s, tcr) == 8 &&
    __builtin_offsetof(struct lv_mix_boot_s, ttbr0) == 16 && __builtin_offsetof(struct lv_mix_boot_s, ttbr1) == 24,
    "lv_mix_boot: start.s uses these offsets");
struct lv_mix_boot_s lv_mix_boot __attribute__((aligned(64)));

uint32_t lv_mix_tlbi;                   /* 1: every kernel TLB flush is a full one while a CPU is on the mirror */
uint64_t lv_mix_4k_psets;               /* clusters with a CPU on the mirror: kernel-map threads only */
int32_t lv_mix_kpref_cluster = -1;      /* the cluster kernel threads prefer (lv_mix_kpref), -1 none */
uint32_t lv_mix_kpref = 1;
static uint32_t lvm_mode;               /* lv_mix */
static uint64_t lvm_4k_req;             /* lv_mix_4k_cpus */
static uint32_t lvm_at_n = 64;          /* lv_mix_at */
static uint32_t lvm_ready;              /* mirror built, V=P table ready */
static pmap_paddr_t lvm_vp_pa;
static uint64_t lvm_net, lvm_repairs, lvm_moves, lvm_kfail;
static uint64_t lvm_rng = 0x9e3779b97f4a7c15ULL;
static vm_offset_t lvm_at_va[256];
static struct {
	uint64_t tcr, ttbr0, ttbr1;
	uint32_t seen, printed;
} lvm_cpu[MAX_CPUS];
static struct {
	vm_offset_t va;
	uint32_t n;
} lvm_kf[MAX_CPUS];
extern vm_address_t start_cpu_paddr;

bool
pmap_shadow_on_4k(void)
{
	uint64_t tcr;

	__asm__ volatile ("mrs %0, TCR_EL1" : "=r"(tcr));
	return ((tcr >> TCR_TG1_GRANULE_SHIFT) & 3) == 2;
}

static uint64_t
lvm_rand(void)
{
	lvm_rng ^= lvm_rng << 13;
	lvm_rng ^= lvm_rng >> 7;
	lvm_rng ^= lvm_rng << 17;
	return lvm_rng;
}

/* the primary walked in software: PA, or LVM_NOPA */
static pmap_paddr_t
lvm_pwalk(vm_offset_t va)
{
	tt_entry_t l1e = lvm_rd(&cpu_tte[(va >> 36) & (LVM_P_N - 1)]);
	if (!LVM_IS_TABLE(l1e)) {
		return LVM_NOPA;
	}
	tt_entry_t l2e = lvm_rd(lvm_kva(l1e & ARM_TTE_TABLE_MASK) + ((va >> 25) & (LVM_P_N - 1)));
	if (LVM_IS_BLOCK(l2e)) {
		return (l2e & LVM_OA_32M) | (va & (LVM_L2_SIZE - 1));
	}
	if (!LVM_IS_TABLE(l2e)) {
		return LVM_NOPA;
	}
	pt_entry_t p = lvm_rd(lvm_kva(l2e & ARM_TTE_TABLE_MASK) + ((va >> 14) & (LVM_P_N - 1)));
	if ((p & ARM_PTE_TYPE_VALID) != ARM_PTE_TYPE_VALID) {
		return LVM_NOPA;
	}
	return (p & LVM_OA_16K) | (va & (ARM_PGBYTES - 1));
}

/* the mirror walked in software: a valid leaf for va? */
static bool
lvm_mwalk(vm_offset_t va)
{
	tt_entry_t v0 = lvm_rd(&lvm_root[(va >> 39) & 0xff]);
	if ((v0 & ARM_TTE_VALID) == 0) {
		return false;
	}
	tt_entry_t v1 = lvm_rd(lvm_kva(v0 & ARM_TTE_TABLE_MASK) + ((va >> 30) & 0x1ff));
	if (!LVM_IS_TABLE(v1)) {
		return false;
	}
	tt_entry_t v2 = lvm_rd(lvm_kva(v1 & ARM_TTE_TABLE_MASK) + ((va >> 21) & 0x1ff));
	if (LVM_IS_BLOCK(v2)) {
		return true;
	}
	if (!LVM_IS_TABLE(v2)) {
		return false;
	}
	pt_entry_t p = lvm_rd(lvm_kva(v2 & ARM_TTE_TABLE_MASK) + ((va >> 12) & 0x1ff));
	return (p & ARM_PTE_TYPE_VALID) == ARM_PTE_TYPE_VALID;
}

/* the hardware walk of this CPU (interrupts off around it: PAR_EL1 is shared) */
static pmap_paddr_t
lvm_at(vm_offset_t va)
{
	uint64_t par;

	__asm__ volatile ("at s1e1r, %0" : : "r"(va));
	__builtin_arm_isb(ISB_SY);
	__asm__ volatile ("mrs %0, PAR_EL1" : "=r"(par));
	if (par & 1) {
		return LVM_NOPA;
	}
	return (par & 0x0000fffffffff000ULL) | (va & 0xfff);
}

/* 4 KiB V=P table for the few start.s instructions between the MMU going on and the jump to the KVA */
static void
lvm_vp_build(void)
{
	pmap_paddr_t l0 = lvm_take(), l1 = lvm_take(), l2 = lvm_take();
	pmap_paddr_t pa = (pmap_paddr_t)start_cpu_paddr & ~(pmap_paddr_t)(ARM_4K_TT_L2_SIZE - 1);

	if (l0 == 0 || l1 == 0 || l2 == 0 || start_cpu_paddr == 0) {
		printf("LVMIX: no V=P table (pool empty or start_cpu_paddr 0): all CPUs stay 16 KiB\n");
		return;
	}
	lvm_kva(l0)[(pa >> 39) & 0x1ff] = l1 | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
	lvm_kva(l1)[(pa >> 30) & 0x1ff] = l2 | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
	for (uint32_t b = 0; b < 2; b++) {
		pmap_paddr_t bpa = pa + (pmap_paddr_t)b * ARM_4K_TT_L2_SIZE;
		if ((bpa >> 30) != (pa >> 30)) {
			break;
		}
		lvm_kva(l2)[(bpa >> 21) & 0x1ff] = bpa | ARM_TTE_BOOT_BLOCK;
	}
	CleanPoC_DcacheRegion_Force((vm_offset_t)lvm_kva(l0), LVM_T4K);
	CleanPoC_DcacheRegion_Force((vm_offset_t)lvm_kva(l1), LVM_T4K);
	CleanPoC_DcacheRegion_Force((vm_offset_t)lvm_kva(l2), LVM_T4K);
	__builtin_arm_dsb(DSB_SY);
	lvm_vp_pa = l0;
}

/* cpu_start(), thread context, before CPU_ON: does this CPU start on the mirror? */
void
pmap_shadow_cpu_prepare(int cpu)
{
	uint64_t bit = 1ULL << cpu;

	if (lvm_mode >= 2 && (lvm_4k_req & bit) != 0) {
		for (uint32_t i = 0; i < 100 && os_atomic_load(&lvm_ready, acquire) == 0; i++) {
			assert_wait_timeout((event_t)&lvm_ready, THREAD_UNINT, 100, NSEC_PER_MSEC);
			(void)thread_block(THREAD_CONTINUE_NULL);
		}
		if (os_atomic_load(&lvm_ready, acquire) != 0) {
			processor_t p = cpu_to_processor(cpu);
			lv_mix_boot.tcr = (sysreg_restore.tcr_el1 &
			    ~((TCR_TG0_GRANULE_MASK << TCR_TG0_GRANULE_SHIFT) | (3ULL << TCR_TG1_GRANULE_SHIFT))) |
			    TCR_TG0_GRANULE_4KB | TCR_TG1_GRANULE_4KB;
			lv_mix_boot.ttbr0 = lvm_vp_pa;
			lv_mix_boot.ttbr1 = lvm_root_pa;
			os_atomic_store(&lv_mix_4k_active, 1, seq_cst);         /* before the CPU can hold a 4 KiB entry */
			if (p != PROCESSOR_NULL && p->processor_set != PROCESSOR_SET_NULL) {
				uint32_t cl = p->processor_set->pset_cluster_id;
				os_atomic_or(&lv_mix_4k_psets, 1ULL << cl, seq_cst);
				if (lv_mix_kpref != 0) {
					lv_mix_kpref_cluster = (int32_t)cl;
				}
			}
			lv_mix_boot.mask |= bit;
			printf("LVMIX cpu%d starts on the 4 KiB mirror: tcr 0x%llx ttbr0 0x%llx ttbr1 0x%llx\n", cpu,
			    lv_mix_boot.tcr, lv_mix_boot.ttbr0, lv_mix_boot.ttbr1);
		} else {
			lv_mix_boot.mask &= ~bit;
			printf("LVMIX cpu%d: mirror not ready after 10 s, starts in 16 KiB mode\n", cpu);
		}
	}
	/* always: start.s reads this with the MMU off on every non-boot start, even when it stays 0 */
	CleanPoC_DcacheRegion_Force((vm_offset_t)&lv_mix_boot, sizeof(lv_mix_boot));
	__builtin_arm_dsb(DSB_SY);
}

/* arm_init_cpu(), on the CPU itself: what it runs with (printed by the mirror thread) */
void
pmap_shadow_cpu_up(int cpu)
{
	uint64_t v;

	if (cpu < 0 || cpu >= MAX_CPUS) {
		return;
	}
	__asm__ volatile ("mrs %0, TCR_EL1" : "=r"(v));
	lvm_cpu[cpu].tcr = v;
	__asm__ volatile ("mrs %0, TTBR1_EL1" : "=r"(v));
	lvm_cpu[cpu].ttbr1 = v;
	__asm__ volatile ("mrs %0, TTBR0_EL1" : "=r"(v));
	lvm_cpu[cpu].ttbr0 = v;
	os_atomic_inc(&lvm_cpu[cpu].seen, release);
}

/* pmap_switch_user_ttb on a 4 KiB CPU with a user pmap: TTBR0 stays invalid, the thread is preempted away */
void
pmap_shadow_user_blocked(void)
{
	os_atomic_inc(&lvm_net, relaxed);
	ast_on(AST_PREEMPT | AST_URGENT);
}

/* kernel-VA translation fault on a 4 KiB CPU: bring the mirror up to date for that 32 MiB (no blocking) */
bool
pmap_shadow_kfault(vm_offset_t va)
{
	if (lvm_root == NULL || (va >> 47) != 0x1ffffULL || !pmap_shadow_on_4k()) {
		return false;
	}
	int c = cpu_number();
	vm_offset_t pg = va & ~(vm_offset_t)0xfff;
	if (c >= 0 && c < MAX_CPUS) {
		if (lvm_kf[c].va == pg) {
			if (++lvm_kf[c].n > 3) {
				os_atomic_inc(&lvm_kfail, relaxed);
				return false;           /* repaired three times and still faulting: the normal path decides */
			}
		} else {
			lvm_kf[c].va = pg;
			lvm_kf[c].n = 1;
		}
	}
	tt_entry_t l1e = lvm_rd(&cpu_tte[(va >> 36) & (LVM_P_N - 1)]);
	if (!LVM_IS_TABLE(l1e)) {
		return false;
	}
	const tt_entry_t *p2 = lvm_kva(l1e & ARM_TTE_TABLE_MASK) + ((va >> 25) & (LVM_P_N - 1));
	tt_entry_t e = lvm_rd(p2);
	vm_map_address_t va32 = va & ~(vm_offset_t)(LVM_L2_SIZE - 1);

	os_atomic_inc(&lvm_building, relaxed);
	os_atomic_thread_fence(seq_cst);
	if (LVM_IS_TABLE(e)) {
		(void)lvm_table(phystokv(e & ARM_TTE_TABLE_MASK), va32);
	}
	lvm_link(va32, p2, l1e);
	os_atomic_dec(&lvm_building, release);
	if (!lvm_mwalk(va)) {
		return false;
	}
	os_atomic_inc(&lvm_repairs, relaxed);
	__asm__ volatile ("tlbi vaae1, %0" : : "r"(tlbi_addr(va)));
	__builtin_arm_dsb(DSB_NSH);
	__builtin_arm_isb(ISB_SY);
	return true;
}

/*
 * vm_map_switch(), preemption disabled once by it: a user map is never loaded on a 4 KiB CPU, so the kernel
 * thread moves to P first (soft binding to the P cluster = ours) and drops that binding back on the kernel map.
 */
void
pmap_shadow_map_switch(vm_map_t map)
{
	thread_t th = current_thread();
	uint32_t p_id = master_processor->processor_set->pset_id;

	if (map == kernel_map) {
		if ((th->sched_flags & TH_SFLAG_BOUND_SOFT) && th->th_bound_cluster_id == p_id) {
			spl_t s = splsched();
			thread_lock(th);
			th->sched_flags &= ~TH_SFLAG_BOUND_SOFT;
			th->th_bound_cluster_id = THREAD_BOUND_CLUSTER_NONE;
			thread_unlock(th);
			splx(s);
		}
		return;
	}
	for (uint32_t i = 0; i < 4 && pmap_shadow_on_4k(); i++) {
		if (get_preemption_level() != 1 || !ml_get_interrupts_enabled() || th->bound_processor != PROCESSOR_NULL ||
		    (th->th_bound_cluster_id != THREAD_BOUND_CLUSTER_NONE && th->th_bound_cluster_id != p_id)) {
			os_atomic_inc(&lvm_net, relaxed);       /* cannot move: pmap_switch_user_ttb's guard takes over */
			return;
		}
		enable_preemption();
		thread_bind_cluster_type(th, 'P', true);        /* blocks, resumes on P */
		disable_preemption();
		os_atomic_inc(&lvm_moves, relaxed);
	}
}

/* after the first build: V=P table, then CPUs may start on the mirror; the thread itself stays on cpu0 */
static void
lvm_mix_ready(void)
{
	if (lvm_mode < 2) {
		return;
	}
	(void)thread_bind(master_processor);
	(void)thread_block(THREAD_CONTINUE_NULL);
	if (lvm_4k_req != 0) {
		lvm_vp_build();
	}
	printf("LVMIX mix: lv_mix 2, 4K cpus 0x%llx, tlbi %u, kpref %u, at %u, root 0x%llx vp 0x%llx\n",
	    lvm_4k_req, lv_mix_tlbi, lv_mix_kpref, lvm_at_n, lvm_root_pa, lvm_vp_pa);
	if (lvm_vp_pa != 0) {
		os_atomic_store(&lvm_ready, 1, release);
		thread_wakeup((event_t)&lvm_ready);
	}
}

static void
lvm_mix_cpu_lines(void)
{
	for (int c = 0; c < MAX_CPUS; c++) {
		uint32_t s = os_atomic_load(&lvm_cpu[c].seen, acquire);
		if (s != lvm_cpu[c].printed) {
			lvm_cpu[c].printed = s;
			printf("LVMIX cpu%d tcr 0x%llx ttbr1 0x%llx ttbr0 0x%llx gran %s (start %u)\n", c, lvm_cpu[c].tcr,
			    lvm_cpu[c].ttbr1, lvm_cpu[c].ttbr0, ((lvm_cpu[c].tcr >> TCR_TG1_GRANULE_SHIFT) & 3) == 2 ? "4K" : "16K", s);
		}
	}
}

/* kernel VAs for the AT check: fixed objects, physmap pages, random valid leaves of mirrored tables */
static uint32_t
lvm_at_pick(uint32_t want)
{
	uint32_t k = 0, local = 0;
	const vm_offset_t fixed[] = {
		(vm_offset_t)&lv_mix_boot, (vm_offset_t)lvm_tbls, (vm_offset_t)current_thread(), (vm_offset_t)&local,
		(vm_offset_t)&lvm_at_pick, (vm_offset_t)getCpuDatap(), (vm_offset_t)kernel_pmap, (vm_offset_t)lvm_root,
	};

	for (uint32_t i = 0; i < sizeof(fixed) / sizeof(fixed[0]) && k < want; i++) {
		lvm_at_va[k++] = fixed[i];
	}
	for (uint32_t i = 0; i < want / 4 && k < want && lvm_npages != 0; i++) {
		lvm_at_va[k++] = phystokv(lvm_pages[lvm_rand() % lvm_npages]) + (lvm_rand() & (PAGE_SIZE - 8));
	}
	for (uint32_t tries = 0; k < want && tries < 16 * want; tries++) {
		const struct lvm_tbl *t = &lvm_tbls[lvm_rand() & (lvm_nslots - 1)];
		uint64_t key = os_atomic_load(&t->key, acquire);
		if (key == 0 || os_atomic_load(&t->live, relaxed) == 0) {
			continue;
		}
		uint32_t i = (uint32_t)(lvm_rand() % LVM_P_N);
		pt_entry_t p = lvm_rd(&((const pt_entry_t *)key)[i]);
		if ((p & ARM_PTE_TYPE_VALID) != ARM_PTE_TYPE_VALID) {
			continue;
		}
		lvm_at_va[k++] = t->va + (uint64_t)i * ARM_PGBYTES + (lvm_rand() & (ARM_PGBYTES - 8));
	}
	return k;
}

/* on the 4 KiB CPU itself: AT S1E1R against a software walk of the primary */
static void
lvm_at_check(int cpu)
{
	processor_t p = cpu_to_processor(cpu);
	uint32_t n, bad = 0;
	vm_offset_t fva = 0;
	pmap_paddr_t fhw = 0, fsw = 0;
	bool on = false;

	if (p == PROCESSOR_NULL || (p->state != PROCESSOR_RUNNING && p->state != PROCESSOR_IDLE &&
	    p->state != PROCESSOR_DISPATCHING)) {
		printf("LVMIX at: cpu%d not running\n", cpu);
		return;
	}
	n = lvm_at_pick(lvm_at_n);
	processor_t prev = thread_bind(p);
	(void)thread_block(THREAD_CONTINUE_NULL);
	if (cpu_number() == cpu && pmap_shadow_on_4k()) {
		on = true;
		for (uint32_t i = 0; i < n; i++) {
			for (uint32_t a = 0; a < 2; a++) {
				boolean_t s = ml_set_interrupts_enabled(FALSE);
				pmap_paddr_t hw = lvm_at(lvm_at_va[i]), sw = lvm_pwalk(lvm_at_va[i]);
				(void)ml_set_interrupts_enabled(s);
				if (hw == sw) {
					break;
				}
				if (a == 0) {
					delay(50);
				} else {
					if (bad++ == 0) {
						fva = lvm_at_va[i];
						fhw = hw;
						fsw = sw;
					}
				}
			}
		}
	}
	(void)thread_bind(prev);
	(void)thread_block(THREAD_CONTINUE_NULL);
	printf("LVMIX at: n %u bad %u cpu%d%s (first va 0x%llx hw 0x%llx sw 0x%llx)\n", on ? n : 0, bad, cpu,
	    on ? "" : " not reached in 4 KiB mode", (uint64_t)fva, fhw, fsw);
}

static void
lvm_mix_at_all(void)
{
	if (lvm_mode < 2) {
		return;
	}
	for (int c = 0; c < MAX_CPUS; c++) {
		if (((lv_mix_boot.mask >> c) & 1) && os_atomic_load(&lvm_cpu[c].seen, acquire) != 0) {
			lvm_at_check(c);
		}
	}
	printf("LVMIX mix: repairs %llu net %llu moves %llu kfail %llu\n", os_atomic_load(&lvm_repairs, relaxed),
	    os_atomic_load(&lvm_net, relaxed), os_atomic_load(&lvm_moves, relaxed), os_atomic_load(&lvm_kfail, relaxed));
}
#endif /* TOPAZ_MIXED */

static void __dead2
lvm_thread('''
patch(ps, '''static void __dead2
lvm_thread(''', PHASE_B)
patch(ps, '''	lvm_root = lvm_kva(root);
''', '''	lvm_root = lvm_kva(root);
#if defined(TOPAZ_MIXED)
	lvm_root_pa = root;
#endif
''')
patch(ps, '''	    os_atomic_load(&lvm_pool_n, relaxed));

	for (;;) {''', '''	    os_atomic_load(&lvm_pool_n, relaxed));
#if defined(TOPAZ_MIXED)
	lvm_mix_ready();
#endif

	for (;;) {''')
patch(ps, '''			tick = 0;
			lvm_verify();
		}
''', '''			tick = 0;
			lvm_verify();
#if defined(TOPAZ_MIXED)
			lvm_mix_at_all();
#endif
		}
#if defined(TOPAZ_MIXED)
		lvm_mix_cpu_lines();
#endif
''')
patch(ps, '''	if (on == 0) {
		return;
	}
''', '''	if (on == 0) {
		return;
	}
#if defined(TOPAZ_MIXED)
	lvm_mode = on;
	if (on >= 2) {
		uint64_t m = 0;
		if (PE_parse_boot_argn("lv_mix_4k_cpus", &m, sizeof(m))) {
			lvm_4k_req = m & ~1ULL;         /* never the boot CPU */
		}
		(void)PE_parse_boot_argn("lv_mix_tlbi", &lv_mix_tlbi, sizeof(lv_mix_tlbi));
		(void)PE_parse_boot_argn("lv_mix_kpref", &lv_mix_kpref, sizeof(lv_mix_kpref));
		if (PE_parse_boot_argn("lv_mix_at", &v, sizeof(v)) && v <= 256) {
			lvm_at_n = v;
		}
	}
#endif
''')

# ---------------------------------------------------------------- declarations
patch(f'{tree}/osfmk/arm/pmap/pmap.h', '''extern void pmap_shadow_request_resync(void);
#endif /* __ARM_16K_PG__ */
''', '''extern void pmap_shadow_request_resync(void);
#endif /* __ARM_16K_PG__ */
#if defined(TOPAZ_MIXED)
/* lavender (mk_mixcore.py): phase B, CPUs on the mirror (lv_mix=2, lv_mix_4k_cpus) */
extern uint32_t lv_mix_4k_active;
extern uint32_t lv_mix_tlbi;
extern void pmap_shadow_cpu_prepare(int cpu);
extern void pmap_shadow_cpu_up(int cpu);
extern bool pmap_shadow_on_4k(void);
extern void pmap_shadow_user_blocked(void);
extern bool pmap_shadow_kfault(vm_offset_t va);
extern void pmap_shadow_map_switch(vm_map_t map);
#endif /* TOPAZ_MIXED */
''')

# ---------------------------------------------------------------- pmap.c: TTBR0 guard, TLB stride
pm = f'{tree}/osfmk/arm/pmap/pmap.c'
patch(pm, '''MARK_AS_PMAP_TEXT static void
pmap_switch_user_ttb(pmap_t pmap, pmap_cpu_data_t *cpu_data_ptr)
{
''', '''MARK_AS_PMAP_TEXT static void
pmap_switch_user_ttb(pmap_t pmap, pmap_cpu_data_t *cpu_data_ptr)
{
#if defined(TOPAZ_MIXED)
	if (__improbable(lv_mix_4k_active) && pmap != kernel_pmap && pmap_shadow_on_4k()) {
		pmap_shadow_user_blocked();     /* lavender (mk_mixcore.py): no 16 KiB user table in a 4 KiB CPU's TTBR0 */
		pmap = kernel_pmap;
	}
#endif
''')
patch(pm, '''	asid = pmap->hw_asid;

	if (npages > ARM64_FULL_TLB_FLUSH_THRESHOLD) {
''', '''	asid = pmap->hw_asid;

#if defined(TOPAZ_MIXED)
	if (__improbable(lv_mix_4k_active) && pmap == kernel_pmap) {
		/* lavender (mk_mixcore.py): a CPU walks the 4 KiB mirror - one TLBI per 4 KiB, threshold in 4 KiB steps */
		vm_offset_t s16 = va & ~(vm_offset_t)(ARM_PGBYTES - 1);
		vm_offset_t e16 = (va + length + ARM_PGBYTES - 1) & ~(vm_offset_t)(ARM_PGBYTES - 1);
		if (lv_mix_tlbi || ((e16 - s16) >> 12) > ARM64_FULL_TLB_FLUSH_THRESHOLD) {
			flush_mmu_tlb_async();
		} else {
			flush_mmu_tlb_entries_async(tlbi_asid(asid) | tlbi_addr(s16), tlbi_asid(asid) | tlbi_addr(e16), 4096,
			    last_level_only);
		}
		return;
	}
#endif

	if (npages > ARM64_FULL_TLB_FLUSH_THRESHOLD) {
''')

# ---------------------------------------------------------------- cpu start, start.s, arm_init_cpu
patch(f'{tree}/osfmk/arm64/cpu.c', '''		flush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);
		flush_dcache((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t), FALSE);
''', '''#if defined(TOPAZ_MIXED)
		pmap_shadow_cpu_prepare(cpu);   /* lavender (mk_mixcore.py): lv_mix=2 - start on the 4 KiB kernel mirror? */
#endif
		flush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);
		flush_dcache((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t), FALSE);
''')

ss = f'{tree}/osfmk/arm64/start.s'
patch(ss, '''.macro MSR_VBAR_EL1_X0
''', '''#if defined(TOPAZ_MIXED)
/* lavender (mk_mixcore.py): struct lv_mix_boot_s in osfmk/arm/pmap/pmap_shadow.c */
#define LV_MIX_BOOT_MASK        0
#define LV_MIX_BOOT_TCR         8
#define LV_MIX_BOOT_TTBR0       16
#define LV_MIX_BOOT_TTBR1       24
#endif

.macro MSR_VBAR_EL1_X0
''')
patch(ss, '''	ldr		x1, [x0, SR_RESTORE_TCR_EL1]
	MSR_TCR_EL1_X1
''', '''	ldr		x1, [x0, SR_RESTORE_TCR_EL1]
#if defined(TOPAZ_MIXED)
	/*
	 * lavender (mk_mixcore.py): a CPU whose number is set in lv_mix_boot.mask (lv_mix=2, lv_mix_4k_cpus) starts
	 * with TG0 = TG1 = 4 KiB, TTBR0 = a 4 KiB V=P table and TTBR1 = the kernel's 4 KiB mirror. x27 = &lv_mix_boot
	 * (a PA: the MMU is off) for such a CPU, else 0. The boot CPU's first start (x21 == 0) never looks.
	 */
	mov		x27, xzr
	cbz		x21, 2f
	adrp	x2, EXT(lv_mix_boot)@page
	add		x2, x2, EXT(lv_mix_boot)@pageoff
	ldr		x3, [x2, #LV_MIX_BOOT_MASK]
	ldrsh	x4, [x21, CPU_NUMBER_GS]
	lsr		x3, x3, x4
	tbz		x3, #0, 2f
	mov		x27, x2
	ldr		x1, [x27, #LV_MIX_BOOT_TCR]
2:
#endif
	MSR_TCR_EL1_X1
''')
patch(ss, '''	and		x0, x25, #(TTBR_BADDR_MASK)
	mov		x19, lr
	bl		EXT(set_mmu_ttb)
	mov		lr, x19
	add		x0, x25, PGBYTES
	and		x0, x0, #(TTBR_BADDR_MASK)
	MSR_TTBR1_EL1_X0
''', '''	and		x0, x25, #(TTBR_BADDR_MASK)
#if defined(TOPAZ_MIXED)
	cbz		x27, 2f
	ldr		x0, [x27, #LV_MIX_BOOT_TTBR0]
2:
#endif
	mov		x19, lr
	bl		EXT(set_mmu_ttb)
	mov		lr, x19
	add		x0, x25, PGBYTES
	and		x0, x0, #(TTBR_BADDR_MASK)
#if defined(TOPAZ_MIXED)
	cbz		x27, 2f
	ldr		x0, [x27, #LV_MIX_BOOT_TTBR1]
2:
#endif
	MSR_TTBR1_EL1_X0
''')
patch(ss, '''	cbz		x21, 1f
	adrp	x0, EXT(cpu_ttep)@page
	add		x0, x0, EXT(cpu_ttep)@pageoff
	ldr		x0, [x0]
	MSR_TTBR1_EL1_X0
1:
''', '''	cbz		x21, 1f
	adrp	x0, EXT(cpu_ttep)@page
	add		x0, x0, EXT(cpu_ttep)@pageoff
	ldr		x0, [x0]
#if defined(TOPAZ_MIXED)
	cbz		x27, 2f
	ldr		x0, [x27, #LV_MIX_BOOT_TTBR1]   /* lavender (mk_mixcore.py): the mirror, not cpu_ttep */
2:
#endif
	MSR_TTBR1_EL1_X0
1:
''')

patch(f'{tree}/osfmk/arm/arm_init.c', '''	pmap_clear_user_ttb();
	flush_mmu_tlb();
#endif
''', '''	pmap_clear_user_ttb();
	flush_mmu_tlb();
#if defined(TOPAZ_MIXED)
	if (__improbable(lv_mix_4k_active)) {
		pmap_shadow_cpu_up(cpu_data_ptr->cpu_number);  /* lavender (mk_mixcore.py): TCR / TTBR for the log */
	}
#endif
#endif
''')

# ---------------------------------------------------------------- kernel-VA fault repair
patch(f'{tree}/osfmk/arm64/sleh.c', '''	thread_t thread = current_thread();
	bool recover = find_copyio_recovery_entry(state) != 0;

#ifndef CONFIG_XNUPOST
	(void)expected_fault_handler;
#endif /* CONFIG_XNUPOST */
''', '''	thread_t thread = current_thread();
	bool recover = find_copyio_recovery_entry(state) != 0;

#if defined(TOPAZ_MIXED)
	if (__improbable(lv_mix_4k_active) && is_translation_fault(fault_code) && pmap_shadow_kfault(fault_addr)) {
		return;         /* lavender (mk_mixcore.py): the 4 KiB kernel mirror was behind the primary here */
	}
#endif

#ifndef CONFIG_XNUPOST
	(void)expected_fault_handler;
#endif /* CONFIG_XNUPOST */
''')

# ---------------------------------------------------------------- vm_map_switch
patch(f'{tree}/osfmk/vm/vm_map.c', '''	mp_disable_preemption();
	PMAP_SWITCH_USER(thread, map, cpu_number());
	mp_enable_preemption();
	return oldmap;
''', '''	mp_disable_preemption();
#if defined(TOPAZ_MIXED)
	if (__improbable(lv_mix_4k_active)) {
		pmap_shadow_map_switch(map);    /* lavender (mk_mixcore.py): a user map is never loaded on a 4 KiB CPU */
	}
#endif
	PMAP_SWITCH_USER(thread, map, cpu_number());
	mp_enable_preemption();
	return oldmap;
''')

# ---------------------------------------------------------------- Edge scheduler gate
sc = f'{tree}/osfmk/kern/sched_clutch.c'
patch(sc, '''#if CONFIG_SCHED_EDGE
#include <kern/sched_amp_common.h>
#endif /* CONFIG_SCHED_EDGE */
''', '''#if CONFIG_SCHED_EDGE
#include <kern/sched_amp_common.h>
#endif /* CONFIG_SCHED_EDGE */

#if defined(TOPAZ_MIXED) && CONFIG_SCHED_EDGE
/*
 * lavender (mk_mixcore.py): a cluster that holds a CPU on the 4 KiB kernel mirror (lv_mix=2) runs threads of the
 * kernel map only; lv_mix_kpref makes kernel threads prefer it.
 */
extern uint64_t lv_mix_4k_psets;
extern int32_t lv_mix_kpref_cluster;
extern uint32_t lv_mix_kpref;
extern vm_map_t kernel_map;

static inline bool
lv_mix_pset_4k(processor_set_t pset)
{
	return __improbable(lv_mix_4k_psets != 0) && pset != PROCESSOR_SET_NULL &&
	       ((lv_mix_4k_psets >> pset->pset_cluster_id) & 1) != 0;
}

static inline bool
lv_mix_blocked(processor_set_t pset, thread_t thread)
{
	return lv_mix_pset_4k(pset) && thread->map != kernel_map;
}
#endif
''')
patch(sc, '''	sched_clutch_t clutch = sched_clutch_for_thread(thread);
	sched_bucket_t sched_bucket = thread->th_sched_bucket;
	if (thread->sched_flags & TH_SFLAG_DEPRESSED_MASK) {
		sched_bucket = sched_clutch_thread_bucket_map(thread, thread->base_pri);
	}
''', '''#if defined(TOPAZ_MIXED)
	if (__improbable(lv_mix_kpref_cluster >= 0) && thread->map == kernel_map && thread->sched_pri < BASEPRI_RTQUEUES &&
	    (lv_mix_kpref >= 2 || thread->th_sched_bucket == TH_BUCKET_SHARE_DF ||
	    thread->th_sched_bucket == TH_BUCKET_SHARE_UT || thread->th_sched_bucket == TH_BUCKET_SHARE_BG)) {
		return (uint32_t)lv_mix_kpref_cluster;  /* lavender (mk_mixcore.py) */
	}
#endif
	sched_clutch_t clutch = sched_clutch_for_thread(thread);
	sched_bucket_t sched_bucket = thread->th_sched_bucket;
	if (thread->sched_flags & TH_SFLAG_DEPRESSED_MASK) {
		sched_bucket = sched_clutch_thread_bucket_map(thread, thread->base_pri);
	}
''')
patch(sc, '''		if (sched_edge_pset_available(selected_pset) || (SCHED_CLUTCH_THREAD_CLUSTER_BOUND_SOFT(thread) == false)) {
''', '''		if ((sched_edge_pset_available(selected_pset) || (SCHED_CLUTCH_THREAD_CLUSTER_BOUND_SOFT(thread) == false))
#if defined(TOPAZ_MIXED)
		    && !lv_mix_blocked(selected_pset, thread)          /* lavender (mk_mixcore.py) */
#endif
		    ) {
''')
patch(sc, '''migrate_candidate_available_check:
	locked_pset = sched_edge_switch_pset_lock(selected_pset, locked_pset, switch_pset_locks);
	if (sched_edge_pset_available(selected_pset) == true) {
''', '''migrate_candidate_available_check:
	locked_pset = sched_edge_switch_pset_lock(selected_pset, locked_pset, switch_pset_locks);
	if (sched_edge_pset_available(selected_pset) == true
#if defined(TOPAZ_MIXED)
	    && !lv_mix_blocked(selected_pset, thread)          /* lavender (mk_mixcore.py): unavailable for this thread */
#endif
	    ) {
''')
patch(sc, '''static bool
sched_edge_thread_eligible_for_pset(thread_t thread, processor_set_t pset)
{
''', '''static bool
sched_edge_thread_eligible_for_pset(thread_t thread, processor_set_t pset)
{
#if defined(TOPAZ_MIXED)
	if (lv_mix_blocked(pset, thread)) {
		return false;                   /* lavender (mk_mixcore.py) */
	}
#endif
''')
patch(sc, '''static bool
sched_edge_thread_avoid_processor(processor_t processor, thread_t thread)
{
''', '''static bool
sched_edge_thread_avoid_processor(processor_t processor, thread_t thread)
{
#if defined(TOPAZ_MIXED)
	if (lv_mix_blocked(processor->processor_set, thread)) {
		return true;                    /* lavender (mk_mixcore.py): not on a 4 KiB CPU */
	}
#endif
''')
patch(sc, '''			thread = sched_clutch_thread_unbound_lookup(&steal_from_pset->pset_clutch_root, root_bucket);
			sched_clutch_thread_remove(&steal_from_pset->pset_clutch_root, thread, current_timestamp, SCHED_CLUTCH_BUCKET_OPTIONS_SAMEPRI_RR);
			KDBG(MACHDBG_CODE(DBG_MACH_SCHED_CLUTCH, MACH_SCHED_EDGE_STEAL) | DBG_FUNC_NONE, thread_tid(thread), pset->pset_cluster_id, steal_from_pset->pset_cluster_id, 0);
			sched_update_pset_load_average(steal_from_pset, current_timestamp);
		}
''', '''			thread = sched_clutch_thread_unbound_lookup(&steal_from_pset->pset_clutch_root, root_bucket);
#if defined(TOPAZ_MIXED)
			if (thread != THREAD_NULL && lv_mix_blocked(pset, thread)) {
				thread = THREAD_NULL;   /* lavender (mk_mixcore.py): left where it is */
			} else
#endif
			{
				sched_clutch_thread_remove(&steal_from_pset->pset_clutch_root, thread, current_timestamp, SCHED_CLUTCH_BUCKET_OPTIONS_SAMEPRI_RR);
				KDBG(MACHDBG_CODE(DBG_MACH_SCHED_CLUTCH, MACH_SCHED_EDGE_STEAL) | DBG_FUNC_NONE, thread_tid(thread), pset->pset_cluster_id, steal_from_pset->pset_cluster_id, 0);
				sched_update_pset_load_average(steal_from_pset, current_timestamp);
			}
		}
''')
patch(sc, '''	/* Find highest priority runnable thread on all non-native clusters */
	thread = sched_edge_foreign_runnable_thread_remove(pset, ctime);
	if (thread != THREAD_NULL) {
		return thread;
	}
''', '''	/* Find highest priority runnable thread on all non-native clusters */
#if defined(TOPAZ_MIXED)
	if (!lv_mix_pset_4k(pset))              /* lavender (mk_mixcore.py): no blind pull onto a 4 KiB CPU */
#endif
	{
		thread = sched_edge_foreign_runnable_thread_remove(pset, ctime);
		if (thread != THREAD_NULL) {
			return thread;
		}
	}
''')
print('ok')
