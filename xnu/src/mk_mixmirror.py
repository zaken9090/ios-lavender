"""lavender: mixed granule phase A - a 4 KiB mirror of the kernel's TTBR1 tables, kept in step and verified
(patch 1206, docs/MIXED-GRANULE.md sections 6.1, 6.2, 7; boot-args lv_mix, lv_mix_verify).

The 16 KiB kernel stays as it is. Next to its TTBR1 tables a complete 4 KiB-granule copy ("mirror") is built
and kept in step through hooks in the pmap's PTE / TTE write primitives; a kernel thread compares both every
lv_mix_verify seconds. NOBODY USES the mirror yet: no core loads it into TTBR1 / TCR, TLB flush strides are
unchanged. Compiled only into the 16 KiB build (__ARM_16K_PG__, i.e. topaz_4k=0); the 4 KiB build is untouched.

Geometry (16 KiB build: T1SZ 17, ARM_LARGE_MEMORY, TTBR1 = 0xffff8000_00000000..0xffffffff_ffffffff, 47 bits):
  primary 16K: L1 root [46:36] 2048 x 64 GiB -> L2 [35:25] 2048 x 32 MiB -> L3 [24:14] 2048 x 16 KiB
  mirror   4K: L0 root [46:39] 256 x 512 GiB -> L1 [38:30] 512 x 1 GiB -> L2 [29:21] 512 x 2 MiB
               -> L3 [20:12] 512 x 4 KiB  (same T1SZ 17 with TG1 = 4K: a 4-level walk from L0)
  One primary L3 table (32 MiB) = 16 mirror L3 tables ("slices", 2 MiB each, 64 KiB in all). A valid primary
  leaf -> 4 mirror leaves (output address + n * 4 KiB, contiguous hint cleared, every other bit copied); a
  primary 32 MiB L2 block -> 16 mirror 2 MiB L2 blocks; not valid -> 0. Mirror table descriptors carry the
  primary table descriptor's attribute bits 63:59 (mirror L1 <- primary L1, mirror L2 <- primary L2).

Where it is built: not in arm_vm_init but by the mirror thread, created at STARTUP(THREAD_CALL, LAST) in
kernel_bootstrap_thread (scheduler running, page allocation can block). Each hook re-reads the primary entry
under a spinlock striped by primary table, and the build pass reads each primary table under the same lock,
so a build that runs while other code (or other cores) writes kernel PTEs still converges: the thread sets
lv_mix_live, runs one full pass (timed: the build line), and a second pass for writers that tested
lv_mix_live just before it was set. Every allocation then happens in that thread (blocking is fine there),
and nothing early in boot changes.

Hooks (kernel_pmap only; when lv_mix=0 each is one predictable branch on lv_mix_live, nothing else):
  write_pte_fast (every write_pte / write_pte_strong user): table found in the hash of mirrored kernel L3
    tables -> re-derive that one leaf's 4 mirror entries under the stripe lock (user tables: hash miss);
  pmap_enter_pte after a successful cmpxchg (every pmap_enter* into kernel_pmap);
  pmap_expand after the TTE store (new kernel L2 / L3 table: 16 slices from a pool, link the mirror L2);
  pmap_tte_remove (and so pmap_tte_deallocate) on kernel_pmap: request a full resync (never happens today);
  ml_static_protect after its direct PTE store; arm_vm_prot_finalize (machine_lockdown): request a resync.
A hook never allocates: mirror tables come from a pool of free 4 KiB tables the thread keeps filled
(lv_mix_pool); if the pool is empty the hook counts a miss and requests a resync, which the thread runs
within a second (full pass). Interrupts are off while a mirror lock is held.

Log (printf):
  LVMIX start: verify N s, slots S, pool P, pages max M
  LVMIX build: tables N, slices M, KB K, us T (empty slices E, upper U, pool P)
  LVMIX verify: ptes X bad B missing M (first bad va 0x...) | tables N KB K pool P miss H passes R
    X = valid primary leaves compared (L3 pages + L2 blocks), B = primary entries whose mirror entries differ
    (checked twice, 50 us apart, so a write between its store and its hook is not counted), M = valid primary
    L2 entries with no mirror (table not mirrored, mirror L1/L2 missing). miss = hooks that found the pool
    empty, passes = resync passes after the build.

boot-args: lv_mix (0 = off, default: no allocation, no thread; 1 = build + maintain + verify), lv_mix_verify
(s between full compares, default 10, 0 = no compares), lv_mix_slots (hash slots for mirrored primary L3 tables,
power of 2, default 4096, at most half used = 64 GiB of kernel VA in L3 tables), lv_mix_pool (free 4 KiB
tables kept for hooks, default 256 = 1 MiB), lv_mix_pages (cap on 16 KiB pages the mirror may take, default
4096 = 64 MiB).

Memory: 64 KiB per kernel L3 table (4x the primary) + one 4 KiB mirror L2 table per GiB in use + a few L1 +
pool 1 MiB + hash 320 KiB (80 B x 4096) + page log 32 KiB.

usage: python3 mk_mixmirror.py XNU_TREE
"""
import os
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


SHADOW_C = r'''/*
 * lavender (xnu/src/mk_mixmirror.py): mixed granule, phase A (docs/MIXED-GRANULE.md 6.1, 6.2, 7).
 *
 * A 4 KiB-granule mirror of the kernel's TTBR1 tables, kept in step with the 16 KiB primary tables by
 * hooks in the pmap's PTE / TTE write primitives, and a thread that verifies it. Nobody walks the mirror
 * yet. boot-args lv_mix (0 off), lv_mix_verify, lv_mix_slots, lv_mix_pool, lv_mix_pages.
 *
 * primary 16K: L1 root [46:36] 2048 x 64 GiB -> L2 [35:25] 2048 x 32 MiB -> L3 [24:14] 2048 x 16 KiB
 * mirror   4K: L0 root [46:39] 256 x 512 GiB -> L1 [38:30] 512 x 1 GiB -> L2 [29:21] 512 x 2 MiB
 *              -> L3 [20:12] 512 x 4 KiB; one primary L3 table = 16 mirror L3 tables ("slices").
 *
 * Locks (all spin, taken with interrupts off): stripe (by primary L3 table: slice contents, slot live
 * flag) -> hash (slot insertion); upper (mirror L0 / L1 / L2 entries) -> pool. Stripe and upper are never
 * held together.
 */

#include <arm/pmap/pmap_internal.h>
#include <kern/clock.h>
#include <kern/locks.h>
#include <kern/sched_prim.h>
#include <kern/startup.h>
#include <kern/thread.h>
#include <kern/zalloc.h>
#include <pexpert/pexpert.h>

#if __ARM_16K_PG__

_Static_assert(ARM_PGBYTES == 16384, "lv_mix: 16 KiB primary granule");
_Static_assert(T1SZ_BOOT == 17, "lv_mix: the mirror geometry assumes T1SZ 17");
_Static_assert(ARM_TT_L1_SHIFT == 36 && ARM_TT_L2_SHIFT == 25 && ARM_TT_L3_SHIFT == 14, "lv_mix: 16K levels");

#define LVM_P_N         2048u                           /* entries in a primary table */
#define LVM_VA_BASE     0xffff800000000000ULL           /* VA of primary L1 entry 0 (TTBR1, 47 bits) */
#define LVM_OA_ALL      0x0000fffffffff000ULL           /* output address field, any granule */
#define LVM_OA_16K      0x0000ffffffffc000ULL           /* 16 KiB page */
#define LVM_OA_32M      0x0000fffffe000000ULL           /* 16K-granule L2 block */
#define LVM_TBL_ATTR    0xf800000000000000ULL           /* NSTable APTable XNTable PXNTable */
#define LVM_L1_SIZE     (1ULL << 36)
#define LVM_L2_SIZE     (1ULL << 25)
#define LVM_SLICES      16u                             /* 2 MiB slices per primary L3 table */
#define LVM_PER_SLICE   128u                            /* primary leaves per slice */
#define LVM_T4K         4096u
#define LVM_STRIPES     64u

#define LVM_IS_TABLE(e) (((e) & (ARM_TTE_VALID | ARM_TTE_TYPE_MASK)) == (ARM_TTE_VALID | ARM_TTE_TYPE_TABLE))
#define LVM_IS_BLOCK(e) (((e) & (ARM_TTE_VALID | ARM_TTE_TYPE_MASK)) == (ARM_TTE_VALID | ARM_TTE_TYPE_BLOCK))

struct lvm_tbl {
	uint64_t key;                   /* KVA of the primary L3 table (phystokv, as the pmap writes it); 0 = free */
	uint32_t live;                  /* slices filled and kept in step (changes under the stripe lock) */
	uint32_t pad;
	uint32_t slice[LVM_SLICES];     /* mirror L3 tables, PA >> 12; fixed once the slot is published */
};

uint32_t lv_mix_live;                   /* hooks on; set once by the mirror thread */
static uint32_t lvm_building;           /* > 0 while a full pass runs */
static uint32_t lvm_resync;             /* a hook could not finish its job: full pass wanted */
static uint32_t lvm_verify_s = 10;
static uint32_t lvm_nslots = 4096;
static uint32_t lvm_pool_target = 256;
static uint32_t lvm_max_pages = 4096;

static struct lvm_tbl *lvm_tbls;
static uint32_t lvm_ntbls;
static pmap_paddr_t *lvm_pages;         /* every 16 KiB page the mirror took, to free it later */
static uint32_t lvm_npages;
static pmap_paddr_t lvm_pool;           /* free zeroed 4 KiB tables, linked through their first word */
static uint32_t lvm_pool_n;
static tt_entry_t *lvm_root;            /* mirror L0 */
static uint64_t lvm_miss, lvm_passes, lvm_full;

static LCK_GRP_DECLARE(lvm_grp, "lv_mix");
static LCK_SPIN_DECLARE(lvm_pool_lock, &lvm_grp);
static LCK_SPIN_DECLARE(lvm_upper_lock, &lvm_grp);
static LCK_SPIN_DECLARE(lvm_hash_lock, &lvm_grp);
static lck_spin_t lvm_stripe[LVM_STRIPES];

static inline boolean_t
lvm_lock(lck_spin_t *l)
{
	boolean_t s = ml_set_interrupts_enabled(FALSE);
	lck_spin_lock(l);
	return s;
}

static inline void
lvm_unlock(lck_spin_t *l, boolean_t s)
{
	lck_spin_unlock(l);
	(void)ml_set_interrupts_enabled(s);
}

static inline tt_entry_t *
lvm_kva(pmap_paddr_t pa)
{
	return (tt_entry_t *)phystokv(pa);
}

static inline tt_entry_t
lvm_rd(const tt_entry_t *p)
{
	return *(const volatile tt_entry_t *)p;
}

static inline uint32_t
lvm_hash(vm_offset_t tbl)
{
	return (uint32_t)(((uint64_t)(tbl >> 14) * 0x9e3779b97f4a7c15ULL) >> 40);
}

static inline lck_spin_t *
lvm_stripe_of(vm_offset_t tbl)
{
	return &lvm_stripe[(tbl >> 14) % LVM_STRIPES];
}

void
pmap_shadow_request_resync(void)
{
	os_atomic_store(&lvm_resync, 1, relaxed);
}

/* a hook could not mirror something: a full pass fixes it, unless the hash or the page cap is exhausted */
static void
lvm_missed(void)
{
	os_atomic_inc(&lvm_miss, relaxed);
	if (os_atomic_load(&lvm_ntbls, relaxed) < lvm_nslots / 2 &&
	    (os_atomic_load(&lvm_npages, relaxed) < lvm_max_pages || os_atomic_load(&lvm_pool_n, relaxed) > LVM_SLICES)) {
		pmap_shadow_request_resync();
	}
}

/* 4 mirror leaves of one primary leaf */
static inline tt_entry_t
lvm_leaf(pt_entry_t p, uint32_t n)
{
	if ((p & ARM_PTE_TYPE_VALID) != ARM_PTE_TYPE_VALID) {
		return 0;
	}
	return (p & ~(LVM_OA_ALL | ARM_PTE_HINT_MASK)) | ((p & LVM_OA_16K) + ((uint64_t)n << 12));
}

/* mirror L2 entry n (0..15) of a primary L2 entry; t = its mirrored L3 table, if any */
static inline tt_entry_t
lvm_l2e(tt_entry_t e, const struct lvm_tbl *t, uint32_t n)
{
	if (LVM_IS_TABLE(e)) {
		if (t == NULL) {
			return 0;
		}
		return ((uint64_t)t->slice[n] << 12) | (e & LVM_TBL_ATTR) | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
	}
	if (LVM_IS_BLOCK(e)) {
		return (e & ~(LVM_OA_ALL | ARM_PTE_HINT_MASK)) | ((e & LVM_OA_32M) + ((uint64_t)n << 21));
	}
	return 0;
}

/* lock-free: slots are never removed, the key is published after the slices */
static struct lvm_tbl *
lvm_find(vm_offset_t tbl)
{
	uint32_t mask = lvm_nslots - 1, h = lvm_hash(tbl) & mask;

	for (uint32_t i = 0; i < lvm_nslots; i++) {
		uint64_t k = os_atomic_load(&lvm_tbls[h].key, acquire);
		if (k == (uint64_t)tbl) {
			return &lvm_tbls[h];
		}
		if (k == 0) {
			return NULL;
		}
		h = (h + 1) & mask;
	}
	return NULL;
}

/* stripe lock of tbl held, tbl not in the hash */
static struct lvm_tbl *
lvm_insert(vm_offset_t tbl, const uint32_t *slice)
{
	struct lvm_tbl *t = NULL;

	lck_spin_lock(&lvm_hash_lock);
	if (lvm_ntbls < lvm_nslots / 2) {
		uint32_t mask = lvm_nslots - 1, h = lvm_hash(tbl) & mask;
		while (lvm_tbls[h].key != 0) {
			h = (h + 1) & mask;
		}
		t = &lvm_tbls[h];
		for (uint32_t k = 0; k < LVM_SLICES; k++) {
			t->slice[k] = slice[k];
		}
		t->live = 0;
		os_atomic_store(&t->key, (uint64_t)tbl, release);
		lvm_ntbls++;
	}
	lck_spin_unlock(&lvm_hash_lock);
	return t;
}

static pmap_paddr_t
lvm_take(void)
{
	boolean_t s = lvm_lock(&lvm_pool_lock);
	pmap_paddr_t pa = lvm_pool;

	if (pa != 0) {
		tt_entry_t *w = lvm_kva(pa);
		lvm_pool = w[0];
		w[0] = 0;
		lvm_pool_n--;
	}
	lvm_unlock(&lvm_pool_lock, s);
	return pa;
}

/* pa: a zeroed 4 KiB table */
static void
lvm_put(pmap_paddr_t pa)
{
	tt_entry_t *w = lvm_kva(pa);
	boolean_t s = lvm_lock(&lvm_pool_lock);

	w[0] = lvm_pool;
	lvm_pool = pa;
	lvm_pool_n++;
	lvm_unlock(&lvm_pool_lock, s);
}

/* mirror thread only (may block) */
static void
lvm_refill(uint32_t want)
{
	while (os_atomic_load(&lvm_pool_n, relaxed) < want && lvm_npages < lvm_max_pages) {
		pmap_paddr_t pa = 0;
		if (pmap_pages_alloc_zeroed(&pa, PAGE_SIZE, 0) != KERN_SUCCESS || pa == 0) {
			break;
		}
		lvm_pages[lvm_npages++] = pa;
		for (uint32_t i = 0; i < PAGE_SIZE / LVM_T4K; i++) {
			lvm_put(pa + i * LVM_T4K);
		}
	}
}

/* stripe lock held: all 2048 primary leaves -> the 16 slices */
static void
lvm_fill(const struct lvm_tbl *t, const pt_entry_t *pt)
{
	for (uint32_t k = 0; k < LVM_SLICES; k++) {
		tt_entry_t *m = lvm_kva((pmap_paddr_t)t->slice[k] << 12);
		for (uint32_t i = 0; i < LVM_PER_SLICE; i++) {
			pt_entry_t p = lvm_rd(&pt[k * LVM_PER_SLICE + i]);
			for (uint32_t n = 0; n < 4; n++) {
				m[i * 4 + n] = lvm_leaf(p, n);
			}
		}
	}
}

/* PTE hook: *ptep changed (any pmap; only mirrored kernel L3 tables are in the hash) */
void
pmap_shadow_kpte_written(const pt_entry_t *ptep)
{
	vm_offset_t tbl = (vm_offset_t)ptep & ~(vm_offset_t)(ARM_PGBYTES - 1);
	struct lvm_tbl *t = lvm_find(tbl);

	if (t == NULL) {
		/* not mirrored - unless a pass is about to read this table: then go through its lock */
		os_atomic_thread_fence(seq_cst);
		if (os_atomic_load(&lvm_building, relaxed) == 0) {
			return;
		}
	}
	lck_spin_t *l = lvm_stripe_of(tbl);
	boolean_t s = lvm_lock(l);
	if (t == NULL) {
		t = lvm_find(tbl);
	}
	if (t != NULL && t->live) {
		uint32_t i = (uint32_t)(((vm_offset_t)ptep & (ARM_PGBYTES - 1)) / sizeof(pt_entry_t));
		pt_entry_t p = lvm_rd(ptep);
		tt_entry_t *m = lvm_kva((pmap_paddr_t)t->slice[i / LVM_PER_SLICE] << 12) + (i % LVM_PER_SLICE) * 4;
		for (uint32_t n = 0; n < 4; n++) {
			m[n] = lvm_leaf(p, n);
		}
	}
	lvm_unlock(l, s);
}

/* mirror the primary L3 table at KVA tbl (16 slices from the pool, filled under the stripe lock) */
static struct lvm_tbl *
lvm_table(vm_offset_t tbl)
{
	uint32_t sl[LVM_SLICES];
	uint32_t got = 0;
	struct lvm_tbl *t = lvm_find(tbl);

	if (t == NULL) {
		for (; got < LVM_SLICES; got++) {
			pmap_paddr_t pa = lvm_take();
			if (pa == 0) {
				break;
			}
			sl[got] = (uint32_t)(pa >> 12);
		}
		if (got < LVM_SLICES) {
			while (got > 0) {
				lvm_put((pmap_paddr_t)sl[--got] << 12);
			}
			lvm_missed();
			return NULL;
		}
	}

	lck_spin_t *l = lvm_stripe_of(tbl);
	boolean_t s = lvm_lock(l);
	if (t == NULL) {
		t = lvm_find(tbl);
		if (t == NULL) {
			t = lvm_insert(tbl, sl);
			if (t != NULL) {
				got = 0;                /* the slot owns them now */
			}
		}
	}
	if (t != NULL) {
		lvm_fill(t, (const pt_entry_t *)tbl);
		os_atomic_store(&t->live, 1, release);
	}
	lvm_unlock(l, s);

	while (got > 0) {
		lvm_put((pmap_paddr_t)sl[--got] << 12);
	}
	if (t == NULL) {
		os_atomic_inc(&lvm_full, relaxed);      /* hash full: lv_mix_slots */
	}
	return t;
}

/* upper lock held (or nothing written: create false): mirror L2 table of the GiB at va */
static tt_entry_t *
lvm_m_l2(vm_map_address_t va, tt_entry_t p_l1e, bool create)
{
	tt_entry_t *e0 = &lvm_root[(va >> 39) & 0xff];
	tt_entry_t v0 = lvm_rd(e0);

	if ((v0 & ARM_TTE_VALID) == 0) {
		pmap_paddr_t pa;
		if (!create || (pa = lvm_take()) == 0) {
			return NULL;
		}
		v0 = pa | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
		*e0 = v0;
	}
	tt_entry_t *e1 = lvm_kva(v0 & ARM_TTE_TABLE_MASK) + ((va >> 30) & 0x1ff);
	tt_entry_t v1 = lvm_rd(e1);
	if ((v1 & ARM_TTE_VALID) == 0) {
		pmap_paddr_t pa;
		if (!create || (pa = lvm_take()) == 0) {
			return NULL;
		}
		v1 = pa | (p_l1e & LVM_TBL_ATTR) | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
		*e1 = v1;
	}
	return lvm_kva(v1 & ARM_TTE_TABLE_MASK);
}

/* the 16 mirror L2 entries of the primary L2 entry *p_l2e (32 MiB at va), from its current value */
static void
lvm_link(vm_map_address_t va, const tt_entry_t *p_l2e, tt_entry_t p_l1e)
{
	bool ok = true;

	va &= ~(LVM_L2_SIZE - 1);
	boolean_t s = lvm_lock(&lvm_upper_lock);
	tt_entry_t e = lvm_rd(p_l2e);
	const struct lvm_tbl *t = NULL;
	if (LVM_IS_TABLE(e)) {
		t = lvm_find(phystokv(e & ARM_TTE_TABLE_MASK));
		if (t != NULL && os_atomic_load(&t->live, acquire) == 0) {
			t = NULL;
		}
		ok = (t != NULL);
	}
	bool want = lvm_l2e(e, t, 0) != 0;
	tt_entry_t *m = lvm_m_l2(va, p_l1e, want);
	if (m == NULL) {
		ok = ok && !want;
	} else {
		uint32_t idx = (uint32_t)((va >> 21) & 0x1ff);
		for (uint32_t n = 0; n < LVM_SLICES; n++) {
			m[idx + n] = lvm_l2e(e, t, n);
		}
	}
	lvm_unlock(&lvm_upper_lock, s);
	if (!ok) {
		lvm_missed();
	}
}

/* TTE hook: kernel_pmap's entry *ttep (in a level `level` table, covering va) was written */
void
pmap_shadow_ktte_written(const tt_entry_t *ttep, vm_map_address_t va, unsigned int level)
{
	tt_entry_t e = lvm_rd(ttep);

	if (level == PMAP_TT_L2_LEVEL) {
		if (LVM_IS_TABLE(e)) {
			/* the table is reachable already: a writer that misses the hash must take the stripe lock */
			os_atomic_inc(&lvm_building, relaxed);
			os_atomic_thread_fence(seq_cst);
			(void)lvm_table(phystokv(e & ARM_TTE_TABLE_MASK));
			os_atomic_dec(&lvm_building, release);
		}
		lvm_link(va, ttep, lvm_rd(&cpu_tte[(va >> 36) & (LVM_P_N - 1)]));
	} else if (level == PMAP_TT_L1_LEVEL && LVM_IS_TABLE(e)) {
		const tt_entry_t *l2 = lvm_kva(e & ARM_TTE_TABLE_MASK);
		vm_map_address_t base = va & ~(LVM_L1_SIZE - 1);
		for (uint32_t i = 0; i < LVM_P_N; i++) {
			if (lvm_rd(&l2[i]) != 0) {
				pmap_shadow_ktte_written(&l2[i], base + (uint64_t)i * LVM_L2_SIZE, PMAP_TT_L2_LEVEL);
			}
		}
	} else {
		lvm_missed();
	}
}

/* primary L1 entry not a table: no mirror L1 entries for its 64 GiB */
static void
lvm_clear_l1(vm_map_address_t base)
{
	boolean_t s = lvm_lock(&lvm_upper_lock);
	tt_entry_t v0 = lvm_rd(&lvm_root[(base >> 39) & 0xff]);

	if (v0 & ARM_TTE_VALID) {
		tt_entry_t *l1 = lvm_kva(v0 & ARM_TTE_TABLE_MASK) + ((base >> 30) & 0x1ff);
		for (uint32_t g = 0; g < 64; g++) {
			l1[g] = 0;
		}
	}
	lvm_unlock(&lvm_upper_lock, s);
}

/* full pass (mirror thread): every primary L3 table mirrored and refilled, every mirror L2 entry relinked */
static void
lvm_pass(void)
{
	os_atomic_inc(&lvm_building, relaxed);
	os_atomic_thread_fence(seq_cst);
	lvm_refill(lvm_pool_target);
	for (uint32_t i1 = 0; i1 < LVM_P_N; i1++) {
		tt_entry_t l1e = lvm_rd(&cpu_tte[i1]);
		vm_map_address_t base = LVM_VA_BASE + (uint64_t)i1 * LVM_L1_SIZE;
		if (!LVM_IS_TABLE(l1e)) {
			lvm_clear_l1(base);
			continue;
		}
		const tt_entry_t *l2 = lvm_kva(l1e & ARM_TTE_TABLE_MASK);
		for (uint32_t i2 = 0; i2 < LVM_P_N; i2++) {
			tt_entry_t e = lvm_rd(&l2[i2]);
			if (os_atomic_load(&lvm_pool_n, relaxed) < LVM_SLICES + 4) {
				lvm_refill(lvm_pool_target);
			}
			if (LVM_IS_TABLE(e)) {
				(void)lvm_table(phystokv(e & ARM_TTE_TABLE_MASK));
			}
			lvm_link(base + (uint64_t)i2 * LVM_L2_SIZE, &l2[i2], l1e);
		}
	}
	os_atomic_dec(&lvm_building, release);
}

/* 0 = mirror L2 entries right, 1 = differ, 2 = missing */
static int
lvm_l2_check(vm_map_address_t va, const tt_entry_t *p_l2e, tt_entry_t l1e, const struct lvm_tbl *t)
{
	tt_entry_t e = lvm_rd(p_l2e);
	tt_entry_t v0 = lvm_rd(&lvm_root[(va >> 39) & 0xff]);
	tt_entry_t v1 = (v0 & ARM_TTE_VALID) ? lvm_rd(lvm_kva(v0 & ARM_TTE_TABLE_MASK) + ((va >> 30) & 0x1ff)) : 0;
	uint32_t idx = (uint32_t)((va >> 21) & 0x1ff);

	if ((v1 & ARM_TTE_VALID) == 0) {
		return lvm_l2e(e, t, 0) != 0 ? 2 : 0;
	}
	if ((v1 & LVM_TBL_ATTR) != (l1e & LVM_TBL_ATTR)) {
		return 1;
	}
	const tt_entry_t *m = lvm_kva(v1 & ARM_TTE_TABLE_MASK);
	for (uint32_t n = 0; n < LVM_SLICES; n++) {
		if (lvm_rd(&m[idx + n]) != lvm_l2e(e, t, n)) {
			return 1;
		}
	}
	return 0;
}

/* under the stripe lock: primary leaves whose 4 mirror leaves differ */
static uint32_t
lvm_cmp(const struct lvm_tbl *t, vm_offset_t tbl, vm_map_address_t va, uint64_t *first, uint32_t *valid)
{
	const pt_entry_t *pt = (const pt_entry_t *)tbl;
	uint32_t bad = 0, v = 0;
	lck_spin_t *l = lvm_stripe_of(tbl);
	boolean_t s = lvm_lock(l);

	for (uint32_t i = 0; i < LVM_P_N; i++) {
		pt_entry_t p = lvm_rd(&pt[i]);
		const tt_entry_t *m = lvm_kva((pmap_paddr_t)t->slice[i / LVM_PER_SLICE] << 12) + (i % LVM_PER_SLICE) * 4;
		if ((p & ARM_PTE_TYPE_VALID) == ARM_PTE_TYPE_VALID) {
			v++;
		}
		for (uint32_t n = 0; n < 4; n++) {
			if (lvm_rd(&m[n]) != lvm_leaf(p, n)) {
				if (bad++ == 0 && *first == 0) {
					*first = va + (uint64_t)i * ARM_PGBYTES;
				}
				break;
			}
		}
	}
	lvm_unlock(l, s);
	*valid = v;
	return bad;
}

static void
lvm_verify(void)
{
	uint64_t ptes = 0, bad = 0, missing = 0, first = 0;

	for (uint32_t i1 = 0; i1 < LVM_P_N; i1++) {
		tt_entry_t l1e = lvm_rd(&cpu_tte[i1]);
		vm_map_address_t base = LVM_VA_BASE + (uint64_t)i1 * LVM_L1_SIZE;
		if (!LVM_IS_TABLE(l1e)) {
			tt_entry_t v0 = lvm_rd(&lvm_root[(base >> 39) & 0xff]);
			if (v0 & ARM_TTE_VALID) {
				const tt_entry_t *l1 = lvm_kva(v0 & ARM_TTE_TABLE_MASK) + ((base >> 30) & 0x1ff);
				for (uint32_t g = 0; g < 64; g++) {
					if (lvm_rd(&l1[g]) != 0) {
						bad++;
						first = first ? first : base;
						break;
					}
				}
			}
			continue;
		}
		const tt_entry_t *l2 = lvm_kva(l1e & ARM_TTE_TABLE_MASK);
		for (uint32_t i2 = 0; i2 < LVM_P_N; i2++) {
			vm_map_address_t va = base + (uint64_t)i2 * LVM_L2_SIZE;
			tt_entry_t e = lvm_rd(&l2[i2]);
			const struct lvm_tbl *t = NULL;
			vm_offset_t tbl = 0;
			if (LVM_IS_TABLE(e)) {
				tbl = phystokv(e & ARM_TTE_TABLE_MASK);
				t = lvm_find(tbl);
				if (t == NULL || os_atomic_load(&t->live, acquire) == 0) {
					missing++;
					first = first ? first : va;
					continue;
				}
			} else if (LVM_IS_BLOCK(e)) {
				ptes++;
			}
			int r = lvm_l2_check(va, &l2[i2], l1e, t);
			if (r != 0) {
				delay(50);
				r = lvm_l2_check(va, &l2[i2], l1e, t);
				if (r == 2) {
					missing++;
				} else if (r == 1) {
					bad++;
				}
				if (r != 0 && first == 0) {
					first = va;
				}
			}
			if (t != NULL) {
				uint64_t f = 0;
				uint32_t v = 0;
				if (lvm_cmp(t, tbl, va, &f, &v) != 0) {
					delay(50);
					f = 0;
					bad += lvm_cmp(t, tbl, va, &f, &v);
					first = first ? first : f;
				}
				ptes += v;
			}
		}
	}
	printf("LVMIX verify: ptes %llu bad %llu missing %llu (first bad va 0x%llx) | tables %u KB %u pool %u miss %llu passes %llu\n",
	    ptes, bad, missing, first, lvm_ntbls, lvm_npages * (uint32_t)(PAGE_SIZE / 1024),
	    os_atomic_load(&lvm_pool_n, relaxed), os_atomic_load(&lvm_miss, relaxed), lvm_passes);
}

/* empty slices (all 512 entries 0) and mirror upper tables (L0 + L1 + L2) */
static void
lvm_stats(uint32_t *live, uint32_t *empty, uint32_t *upper)
{
	uint32_t nl = 0, ne = 0, nu = 1;

	for (uint32_t h = 0; h < lvm_nslots; h++) {
		if (os_atomic_load(&lvm_tbls[h].key, acquire) == 0 || os_atomic_load(&lvm_tbls[h].live, relaxed) == 0) {
			continue;
		}
		nl++;
		for (uint32_t k = 0; k < LVM_SLICES; k++) {
			const tt_entry_t *m = lvm_kva((pmap_paddr_t)lvm_tbls[h].slice[k] << 12);
			uint32_t i = 0;
			while (i < LVM_T4K / sizeof(tt_entry_t) && lvm_rd(&m[i]) == 0) {
				i++;
			}
			ne += (i == LVM_T4K / sizeof(tt_entry_t));
		}
	}
	for (uint32_t i0 = 0; i0 < 256; i0++) {
		tt_entry_t v0 = lvm_rd(&lvm_root[i0]);
		if ((v0 & ARM_TTE_VALID) == 0) {
			continue;
		}
		nu++;
		const tt_entry_t *l1 = lvm_kva(v0 & ARM_TTE_TABLE_MASK);
		for (uint32_t i = 0; i < 512; i++) {
			nu += (lvm_rd(&l1[i]) & ARM_TTE_VALID) ? 1 : 0;
		}
	}
	*live = nl;
	*empty = ne;
	*upper = nu;
}

static void __dead2
lvm_thread(__unused void *arg, __unused wait_result_t wr)
{
	uint32_t tick = 0;

	printf("LVMIX start: verify %u s, slots %u, pool %u, pages max %u\n", lvm_verify_s, lvm_nslots,
	    lvm_pool_target, lvm_max_pages);
	lvm_refill(lvm_pool_target);
	pmap_paddr_t root = lvm_take();
	if (root == 0) {
		printf("LVMIX: no memory for the mirror root, mirror off\n");
		for (;;) {
			assert_wait_timeout((event_t)&lvm_resync, THREAD_UNINT, 3600, NSEC_PER_SEC);
			(void)thread_block(THREAD_CONTINUE_NULL);
		}
	}
	lvm_root = lvm_kva(root);

	uint64_t t0 = mach_absolute_time(), ns = 0;
	os_atomic_inc(&lvm_building, relaxed);  /* before any hook can run */
	os_atomic_store(&lv_mix_live, 1, relaxed);
	os_atomic_thread_fence(seq_cst);
	lvm_pass();
	os_atomic_dec(&lvm_building, release);
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	lvm_pass();     /* writers that tested lv_mix_live just before it was set */

	uint32_t live = 0, empty = 0, upper = 0;
	lvm_stats(&live, &empty, &upper);
	printf("LVMIX build: tables %u, slices %u, KB %u, us %llu (empty slices %u, upper %u, pool %u)\n",
	    live, live * LVM_SLICES, lvm_npages * (uint32_t)(PAGE_SIZE / 1024), ns / 1000, empty, upper,
	    os_atomic_load(&lvm_pool_n, relaxed));

	for (;;) {
		assert_wait_timeout((event_t)&lvm_resync, THREAD_UNINT, 1, NSEC_PER_SEC);
		(void)thread_block(THREAD_CONTINUE_NULL);
		lvm_refill(lvm_pool_target);
		if (os_atomic_xchg(&lvm_resync, 0, relaxed) != 0) {
			lvm_pass();
			lvm_passes++;
		}
		if (lvm_verify_s != 0 && ++tick >= lvm_verify_s) {
			tick = 0;
			lvm_verify();
		}
	}
}

static void
lvm_startup(void)
{
	uint32_t on = 0, v;
	thread_t th;

	(void)PE_parse_boot_argn("lv_mix", &on, sizeof(on));
	if (on == 0) {
		return;
	}
	if (PE_parse_boot_argn("lv_mix_verify", &v, sizeof(v))) {
		lvm_verify_s = v;
	}
	if (PE_parse_boot_argn("lv_mix_slots", &v, sizeof(v)) && v >= 256 && v <= 65536 && (v & (v - 1)) == 0) {
		lvm_nslots = v;
	}
	if (PE_parse_boot_argn("lv_mix_pool", &v, sizeof(v)) && v >= 64 && v <= 16384) {
		lvm_pool_target = v;
	}
	if (PE_parse_boot_argn("lv_mix_pages", &v, sizeof(v)) && v >= 64 && v <= 65536) {
		lvm_max_pages = v;
	}
	for (uint32_t i = 0; i < LVM_STRIPES; i++) {
		lck_spin_init(&lvm_stripe[i], &lvm_grp, LCK_ATTR_NULL);
	}
	lvm_tbls = zalloc_permanent(sizeof(struct lvm_tbl) * lvm_nslots, ZALIGN(struct lvm_tbl));
	lvm_pages = zalloc_permanent(sizeof(pmap_paddr_t) * lvm_max_pages, ZALIGN(pmap_paddr_t));
	if (kernel_thread_start_priority(lvm_thread, NULL, MINPRI_KERNEL, &th) != KERN_SUCCESS) {
		printf("LVMIX: no thread, mirror off\n");
		return;
	}
	thread_set_thread_name(th, "lv_mix");
	thread_deallocate(th);
}
STARTUP(THREAD_CALL, STARTUP_RANK_LAST, lvm_startup);

#endif /* __ARM_16K_PG__ */
'''

# ---- the new file and its build entry ----
open(f'{tree}/osfmk/arm/pmap/pmap_shadow.c', 'w', newline='\n').write(SHADOW_C)
patch(f'{tree}/osfmk/conf/files.arm64', '''osfmk/arm/pmap/pmap_misc.c		optional nos_arm_pmap
''', '''osfmk/arm/pmap/pmap_misc.c		optional nos_arm_pmap
osfmk/arm/pmap/pmap_shadow.c		optional nos_arm_pmap
''')

# ---- declarations ----
patch(f'{tree}/osfmk/arm/pmap/pmap.h', '''extern pmap_paddr_t cpu_ttep; /* Physical translation table addr */
''', '''extern pmap_paddr_t cpu_ttep; /* Physical translation table addr */

#if __ARM_16K_PG__
/* lavender (mk_mixmirror.py): 4 KiB mirror of the kernel's TTBR1 tables (pmap_shadow.c, boot-arg lv_mix) */
extern uint32_t lv_mix_live;
extern void pmap_shadow_kpte_written(const pt_entry_t *ptep);
extern void pmap_shadow_ktte_written(const tt_entry_t *ttep, vm_map_address_t va, unsigned int level);
extern void pmap_shadow_request_resync(void);
#endif /* __ARM_16K_PG__ */
''')

# ---- hooks in the pmap ----
pm = f'{tree}/osfmk/arm/pmap/pmap.c'
patch(pm, '''	} else {
		*ptep = pte;
	}
	__unreachable_ok_pop
}
''', '''	} else {
		*ptep = pte;
	}
	__unreachable_ok_pop
#if __ARM_16K_PG__
	if (__improbable(lv_mix_live)) {
		pmap_shadow_kpte_written(ptep);         /* lavender (mk_mixmirror.py): kernel 4 KiB mirror */
	}
#endif
}
''')
patch(pm, '''		success = os_atomic_cmpxchgv(pte_p, *old_pte, new_pte, old_pte, acq_rel);
	}
	__unreachable_ok_pop
''', '''		success = os_atomic_cmpxchgv(pte_p, *old_pte, new_pte, old_pte, acq_rel);
#if __ARM_16K_PG__
		if (__improbable(lv_mix_live) && success && pmap == kernel_pmap) {
			pmap_shadow_kpte_written(pte_p);        /* lavender (mk_mixmirror.py) */
		}
#endif
	}
	__unreachable_ok_pop
''')
patch(pm, '''				*tte_p = (pa & ARM_TTE_TABLE_MASK) | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
''', '''				*tte_p = (pa & ARM_TTE_TABLE_MASK) | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
#if __ARM_16K_PG__
				if (__improbable(lv_mix_live) && pmap == kernel_pmap) {
					pmap_shadow_ktte_written(tte_p, v, ttlevel);    /* lavender (mk_mixmirror.py) */
				}
#endif
''')
patch(pm, '''	*ttep = (tt_entry_t) 0;
	FLUSH_PTE_STRONG();
''', '''	*ttep = (tt_entry_t) 0;
#if __ARM_16K_PG__
	if (__improbable(lv_mix_live) && pmap == kernel_pmap) {
		pmap_shadow_request_resync();           /* lavender (mk_mixmirror.py): kernel tables are never removed */
	}
#endif
	FLUSH_PTE_STRONG();
''')

# ---- static paths ----
mr = f'{tree}/osfmk/arm64/machine_routines.c'
patch(mr, '''					*pte_p = ptmp;
''', '''					*pte_p = ptmp;
#if __ARM_16K_PG__
					if (__improbable(lv_mix_live)) {
						pmap_shadow_kpte_written(pte_p);    /* lavender (mk_mixmirror.py) */
					}
#endif
''')
vi = f'{tree}/osfmk/arm64/arm_vm_init.c'
patch(vi, '''	arm_vm_page_granular_RNX(segDATACONSTB, segSizeDATACONST, ARM64_GRANULE_ALLOW_BLOCK);

	__builtin_arm_dsb(DSB_ISH);
	flush_mmu_tlb();
}
''', '''	arm_vm_page_granular_RNX(segDATACONSTB, segSizeDATACONST, ARM64_GRANULE_ALLOW_BLOCK);

	__builtin_arm_dsb(DSB_ISH);
	flush_mmu_tlb();
#if __ARM_16K_PG__
	if (__improbable(lv_mix_live)) {
		pmap_shadow_request_resync();   /* lavender (mk_mixmirror.py): static PTEs changed without hooks */
	}
#endif
}
''')
print('ok')
