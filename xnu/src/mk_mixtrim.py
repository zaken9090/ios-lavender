"""lavender mixed granule: a memory budget for the user shadows, and a pool reserve for the kernel mirror (patch 1254).

Since 1248 every process has a shadow; a 2 MiB slice of its tables (one 4 KiB table) is made the first time one of
its threads touches that range on a Silver core and kept until the primary table goes. Runs of 2026-12-04: ~12 000
slices, about 48 MB of RAM (with seven daemons on Silver: ~900, 3.7 MB). With every process's utility / background
threads preferring Silver (run xbo1) the pool and the page cap ran out: kernel-mirror updates were missed with no
full pass to repair them ("verify bad 1 missing 1") - a wrong translation on a Silver core is possible then.

Now:
- lv_mix_uslices (default 4096 = 16 MB): when the user slices pass it, or the pool falls below the reserve, the mirror
  thread trims: every shadow's links cleared (upper lock), a full TLB flush, every user slice taken back (stripe locks
  inside the upper lock), zeroed and returned after a second flush. Slices are made again on demand by the next
  translation fault on a Silver core. A generation count (odd while trimming) keeps a fill that read a slice before
  the trim from linking it after.
- lv_mix_ureserve (default 64 tables): a user fill does not take the pool below it; the kernel mirror can.
- A shadow broken only because the pool was empty is whole again after a trim.
Line "LVMIX trim: N trims, slices freed F, user slices now U (budget B)".

usage: python mk_mixtrim.py XNU_TREE   (after mk_mixclean.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'

# counters and tunables
patch(S, '''static uint64_t lvm_ufills, lvm_ufix, lvm_ubroken, lvm_unoslot, lvm_ufreed, lvm_ucleared, lvm_uloop;
''', '''static uint64_t lvm_ufills, lvm_ufix, lvm_ubroken, lvm_unoslot, lvm_ufreed, lvm_ucleared, lvm_uloop;
/* (mk_mixtrim.py) */
static uint32_t lvm_uslices;                    /* user slices in use */
static uint32_t lvm_uslices_max = 4096;         /* lv_mix_uslices: trim above this (16 MB); 0 = never */
static uint32_t lvm_ureserve = 64;              /* lv_mix_ureserve: pool tables a user fill leaves for the kernel mirror */
static uint32_t lvm_ugen;                       /* odd while a trim runs */
static uint64_t lvm_trims, lvm_trim_freed;
''')

# a user fill: generation, reserve
patch(S, '''	int ret = 0;
	pmap_paddr_t spa = 0;
	bool fixed = false, bbm = false;

	pmap_lock(pmap, PMAP_LOCK_SHARED);
''', '''	int ret = 0;
	pmap_paddr_t spa = 0;
	bool fixed = false, bbm = false;
	uint32_t gen = os_atomic_load(&lvm_ugen, acquire);     /* (mk_mixtrim.py) */

	if (gen & 1) {
		return -3;              /* a trim runs: try again */
	}
	pmap_lock(pmap, PMAP_LOCK_SHARED);
''')
patch(S, '''	if (t == NULL || os_atomic_load(&t->slice[k], relaxed) == 0) {
		if ((spa = lvm_take()) == 0) {
			ret = -1;
			goto out;
		}
	}
''', '''	if (t == NULL || os_atomic_load(&t->slice[k], relaxed) == 0) {
		if (os_atomic_load(&lvm_pool_n, relaxed) <= lvm_ureserve || (spa = lvm_take()) == 0) {
			ret = -1;               /* (mk_mixtrim.py) the reserve is the kernel mirror's */
			goto out;
		}
	}
''')
patch(S, '''		__builtin_arm_dmb(DMB_ISHST);
		os_atomic_store(&t->slice[k], (uint32_t)(spa >> 12), release);
		spa = 0;
		t->va = va & ~(LVM_L2_SIZE - 1);
''', '''		__builtin_arm_dmb(DMB_ISHST);
		os_atomic_store(&t->slice[k], (uint32_t)(spa >> 12), release);
		spa = 0;
		t->va = va & ~(LVM_L2_SIZE - 1);
		if (t->user) {
			os_atomic_inc(&lvm_uslices, relaxed);   /* (mk_mixtrim.py) */
		}
''')
patch(S, '''	s = lvm_lock(&lvm_upper_lock);
	tt_entry_t *m2 = lvm_u_l2(sh, va, true);
	if (m2 == NULL) {
		lvm_unlock(&lvm_upper_lock, s);
		ret = -1;
		goto out;
	}
''', '''	s = lvm_lock(&lvm_upper_lock);
	if (os_atomic_load(&lvm_ugen, relaxed) != gen) {
		lvm_unlock(&lvm_upper_lock, s);         /* (mk_mixtrim.py) the slice may be gone: start again */
		ret = -3;
		goto out;
	}
	tt_entry_t *m2 = lvm_u_l2(sh, va, true);
	if (m2 == NULL) {
		lvm_unlock(&lvm_upper_lock, s);
		ret = -1;
		goto out;
	}
''')

# the retry loop: -3 does not count, -1 marks the shadow "starved" (2) instead of broken for good
patch(S, '''	for (uint32_t a = 0; a < 3; a++) {
		int r = lvm_ufill_once(pmap, sh, va);
''', '''	uint32_t again = 0;
	for (uint32_t a = 0; a < 3; a++) {
		int r = lvm_ufill_once(pmap, sh, va);
		if (r == -3 && again++ < 64) {
			a--;                    /* (mk_mixtrim.py) a trim ran meanwhile */
			if (get_preemption_level() == 0 && ml_get_interrupts_enabled()) {
				assert_wait_timeout((event_t)&lvm_ugen, THREAD_UNINT, 200, NSEC_PER_USEC);
				(void)thread_block(THREAD_CONTINUE_NULL);
			}
			continue;
		}
''')
patch(S, '''broken:
	if (!sh->broken) {
		sh->broken = 1;
''', '''	if (!sh->broken) {
		sh->broken = 2;         /* (mk_mixtrim.py) no pool: whole again after the next trim */
		os_atomic_inc(&lvm_ubroken, relaxed);
	}
	ast_on(AST_PREEMPT | AST_URGENT);
	return false;
broken:
	if (!sh->broken) {
		sh->broken = 1;
''')

# freed with the primary table
patch(S, '''	for (uint32_t j = 0; j < n; j++) {
		lvm_put(pa[j]);
	}
	os_atomic_add(&lvm_ufreed, n, relaxed);
''', '''	for (uint32_t j = 0; j < n; j++) {
		lvm_put(pa[j]);
	}
	os_atomic_add(&lvm_ufreed, n, relaxed);
	os_atomic_sub(&lvm_uslices, n, relaxed);        /* (mk_mixtrim.py) */
''')

# the trim itself, before the verify function
patch(S, '''/* user slices against their primary leaves; shadow links against the primary L2 entries */
''', '''/*
 * (mk_mixtrim.py) mirror thread: every user slice back to the pool. Links first (no Silver walk can reach a slice
 * after the flush), then the slices under their stripe locks, all inside the upper lock so no fill links meanwhile;
 * the generation is odd for the whole time.
 */
static pmap_paddr_t *lvm_trim_buf;
static uint32_t lvm_trim_cap;

static void
lvm_utrim(void)
{
	uint32_t n = 0, want = os_atomic_load(&lvm_uslices, relaxed) + 256;

	if (lvm_trim_cap < want) {
		pmap_paddr_t *b = kalloc_data(want * sizeof(pmap_paddr_t), Z_WAITOK);
		if (b == NULL) {
			return;
		}
		if (lvm_trim_buf != NULL) {
			kfree_data(lvm_trim_buf, lvm_trim_cap * sizeof(pmap_paddr_t));
		}
		lvm_trim_buf = b;
		lvm_trim_cap = want;
	}
	boolean_t s = lvm_lock(&lvm_upper_lock);
	os_atomic_inc(&lvm_ugen, release);              /* odd */
	boolean_t s2 = lvm_lock(&lvm_ush_lock);
	for (struct lvm_ush *sh = lvm_ush_list; sh != NULL; sh = sh->next) {
		tt_entry_t *l0 = lvm_kva(sh->root);
		for (uint32_t a = 0; a < 256; a++) {
			tt_entry_t v0 = lvm_rd(&l0[a]);
			if ((v0 & ARM_TTE_VALID) == 0) {
				continue;
			}
			tt_entry_t *l1 = lvm_kva(v0 & ARM_TTE_TABLE_MASK);
			for (uint32_t b = 0; b < 512; b++) {
				tt_entry_t v1 = lvm_rd(&l1[b]);
				if (v1 & ARM_TTE_VALID) {
					bzero(lvm_kva(v1 & ARM_TTE_TABLE_MASK), LVM_T4K);
				}
			}
		}
	}
	lvm_unlock(&lvm_ush_lock, s2);
	__builtin_arm_dsb(DSB_ISH);
	flush_mmu_tlb();
	for (uint32_t h = 0; h < lvm_nslots && n < lvm_trim_cap; h++) {
		struct lvm_tbl *t = &lvm_tbls[h];
		if (os_atomic_load(&t->key, relaxed) == 0 || !t->user) {
			continue;
		}
		lck_spin_t *l = lvm_stripe_of((vm_offset_t)t->key);
		lck_spin_lock(l);
		for (uint32_t k = 0; k < LVM_SLICES && n < lvm_trim_cap; k++) {
			if (t->slice[k] != 0) {
				lvm_trim_buf[n++] = (pmap_paddr_t)t->slice[k] << 12;
				t->slice[k] = 0;
			}
		}
		lck_spin_unlock(l);
	}
	os_atomic_sub(&lvm_uslices, n, relaxed);
	for (struct lvm_ush *sh = lvm_ush_list; sh != NULL; sh = sh->next) {
		if (sh->broken == 2) {
			sh->broken = 0;
		}
	}
	os_atomic_inc(&lvm_ugen, release);              /* even */
	lvm_unlock(&lvm_upper_lock, s);
	thread_wakeup((event_t)&lvm_ugen);
	__builtin_arm_dsb(DSB_ISH);
	flush_mmu_tlb();
	for (uint32_t j = 0; j < n; j++) {
		bzero(lvm_kva(lvm_trim_buf[j]), LVM_T4K);
		lvm_put(lvm_trim_buf[j]);
	}
	lvm_trims++;
	lvm_trim_freed += n;
}

/* user slices against their primary leaves; shadow links against the primary L2 entries */
''')

# the mirror thread: trim when over budget or short of tables, before the refill
patch(S, '''		(void)thread_block(THREAD_CONTINUE_NULL);
		lvm_refill(lvm_pool_target);
		if (os_atomic_xchg(&lvm_resync, 0, relaxed) != 0) {
''', '''		(void)thread_block(THREAD_CONTINUE_NULL);
#if defined(TOPAZ_MIXED)
		if (os_atomic_load(&lv_mix_ush_ever, relaxed) != 0 &&
		    ((lvm_uslices_max != 0 && os_atomic_load(&lvm_uslices, relaxed) > lvm_uslices_max) ||
		    (os_atomic_load(&lvm_pool_n, relaxed) <= lvm_ureserve + LVM_SLICES && lvm_npages >= lvm_max_pages))) {
			lvm_utrim();                    /* lavender (mk_mixtrim.py) */
			pmap_shadow_request_resync();   /* a kernel update missed for want of tables is repaired now */
		}
#endif
		lvm_refill(lvm_pool_target);
		if (os_atomic_xchg(&lvm_resync, 0, relaxed) != 0) {
''')

# boot-args and the line
patch(S, '''		(void)PE_parse_boot_arg_str("lv_mix_noauto", lvm_noauto, sizeof(lvm_noauto));  /* (mk_mixui.py) */
''', '''		(void)PE_parse_boot_arg_str("lv_mix_noauto", lvm_noauto, sizeof(lvm_noauto));  /* (mk_mixui.py) */
		(void)PE_parse_boot_argn("lv_mix_uslices", &lvm_uslices_max, sizeof(lvm_uslices_max));   /* (mk_mixtrim.py) */
		(void)PE_parse_boot_argn("lv_mix_ureserve", &lvm_ureserve, sizeof(lvm_ureserve));
''')
patch(S, '''	if (lv_mix_auto != 0) {
		/* (mk_mixauto.py) */
''', '''	printf("LVMIX trim: %llu trims, slices freed %llu, user slices now %u (budget %u), pages %u of %u\\n", lvm_trims,
	    lvm_trim_freed, os_atomic_load(&lvm_uslices, relaxed), lvm_uslices_max, lvm_npages, lvm_max_pages);
	if (lv_mix_auto != 0) {
		/* (mk_mixauto.py) */
''')
print('ok')
