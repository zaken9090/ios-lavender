"""lavender: mixed granule phase D - chosen daemons run on the Silver (4 KiB) cores through lazily filled 4 KiB
shadows of their 16 KiB user tables (patch 1214, docs/MIXED-GRANULE.md 6.1-6.4, 7; after 1206-1213).

lv_mix_e=1 (with lv_mix=2): a process whose executable name is in lv_mix_tasks (comma list, "*" = all; default
25 background daemons, see lvm_tasks) gets, at exec (kern_exec.c, before its
strings are copied out), a shadow: a 4 KiB L0 root, L1 / L2 tables made on demand, all from the mirror's pool.
Its threads may then run on an E (4 KiB) CPU, and prefer it (lv_mix_epref=1).

Shadow leaves live in the same slots as the kernel mirror (hash by primary L3 table): a slot of a user table is
marked user, its 16 x 2 MiB slices are made one by one when a 4 KiB CPU first touches that 2 MiB, and kept in
step by the existing PTE hook (write_pte_fast, and now pmap_enter's cmpxchg for every pmap). One slot per L3 table
serves every pmap that links that table (the shared cache's nested tables, the commpage). A slot stays in the hash
for its table address; when the table is freed (pmap_tt_deallocate) its slices are zeroed, a full TLB flush is
made and they go back to the pool. A slot that becomes a kernel table later gets all 16 slices (lvm_unuser).

Fill (sleh: a translation fault from EL0, or from EL1 on a user address, on a 4 KiB CPU): under the pmap's shared
lock walk the primary L1 / L2; L3 table there -> slot (made if new) -> slice of va (made if new, else the 4 leaves
of va are made to match the primary) -> the shadow's L2 entry linked to that slice. Returns "va maps now": else
the normal vm_fault runs and the hook brings the new PTE across. A page that faults 16 times in a row, or no pool
/ no slot, marks the shadow broken: its threads leave E (gate) and stay on P.

Kept in step (the whole span of a removed entry: pmap_trim passes one page): pte_set_wired (the software wired bit: a direct store, so the verify saw it), pmap_tte_remove (user: the shadow's L2 entries of the range cleared before the caller's TLB flush),
pmap_unnest (same), pmap_unmap_commpage (same), pmap_destroy (shadow tables back to the pool after the ASID flush).
TLB: a pmap with a shadow, and nested pmaps once any shadow exists, are flushed in 4 KiB steps (threshold in
4 KiB steps). TTBR0 on a 4 KiB CPU = the shadow root with the pmap's ASID.
Scheduler: the 1208 gate lets threads of shadowed (not broken) pmaps onto E; vm_map_switch to such a map stays.
Verify (every lv_mix_verify s): "LVMIX user: ..." - user slices against the primary leaves, shadow links against
the primary L2 entries.

Boot-args: lv_mix_e (0 default: kernel threads only, phase C), lv_mix_tasks, lv_mix_tset (bit mask over the
names of lv_mix_tasks, 0 = all: boot-args are short), lv_mix_epref (1: E preferred below
default priority, 2: at any priority below RT, 0: never preferred).

usage: python mk_mixuser.py XNU_TREE   (after mk_mixewait.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'

patch(S, '''#include <vm/vm_kern.h>
#endif
''', '''#include <vm/vm_kern.h>
#include <vm/vm_map.h>
#include <kern/kalloc.h>
#endif
''')
patch(S, '''	uint32_t pad;
''', '''	uint32_t user;                  /* lavender (mk_mixuser.py): a user table's slot, slices made one by one (0 = none) */
''')
patch(S, '''static lck_spin_t lvm_stripe[LVM_STRIPES];
''', '''static lck_spin_t lvm_stripe[LVM_STRIPES];
uint32_t lv_mix_ush_ever;               /* lavender (mk_mixuser.py): a user shadow was ever made - user hooks on */
''')
# insert: user flag
patch(S, '''static struct lvm_tbl *
lvm_insert(vm_offset_t tbl, vm_map_address_t va, const uint32_t *slice)
{''', '''static struct lvm_tbl *
lvm_insert(vm_offset_t tbl, vm_map_address_t va, const uint32_t *slice, uint32_t user)
{''')
patch(S, '''		t->live = 0;
		t->va = va;''', '''		t->live = user;         /* a user slot is live at once: its slices are made one by one */
		t->user = user;
		t->va = va;''')
patch(S, '''			t = lvm_insert(tbl, va, sl);''', '''			t = lvm_insert(tbl, va, sl, 0);''')
# kpte hook: a slice may not exist
patch(S, '''	if (t != NULL && t->live) {
		uint32_t i = (uint32_t)(((vm_offset_t)ptep & (ARM_PGBYTES - 1)) / sizeof(pt_entry_t));
		pt_entry_t p = lvm_rd(ptep);
		tt_entry_t *m = lvm_kva((pmap_paddr_t)t->slice[i / LVM_PER_SLICE] << 12) + (i % LVM_PER_SLICE) * 4;
		for (uint32_t n = 0; n < 4; n++) {
			m[n] = lvm_leaf(p, n);
		}
	}''', '''	if (t != NULL && t->live) {
		uint32_t i = (uint32_t)(((vm_offset_t)ptep & (ARM_PGBYTES - 1)) / sizeof(pt_entry_t));
		uint32_t sl = t->slice[i / LVM_PER_SLICE];
		if (sl != 0) {                          /* (a user slot's slice may not be made yet) */
			pt_entry_t p = lvm_rd(ptep);
			tt_entry_t *m = lvm_kva((pmap_paddr_t)sl << 12) + (i % LVM_PER_SLICE) * 4;
			for (uint32_t n = 0; n < 4; n++) {
				m[n] = lvm_leaf(p, n);
			}
		}
	}''')
# lvm_table: a user slot whose table is a kernel table now
patch(S, '''/* mirror the primary L3 table at KVA tbl (16 slices from the pool, filled under the stripe lock) */
static struct lvm_tbl *
lvm_table(vm_offset_t tbl, vm_map_address_t va)
{
	uint32_t sl[LVM_SLICES];
	uint32_t got = 0;
	struct lvm_tbl *t = lvm_find(tbl);
''', '''/* lavender (mk_mixuser.py): the slot of a freed user table, now a kernel table: all 16 slices */
static bool
lvm_unuser(struct lvm_tbl *t, vm_offset_t tbl)
{
	pmap_paddr_t pa[LVM_SLICES];
	uint32_t n = 0;
	bool ok = true;

	for (uint32_t k = 0; k < LVM_SLICES; k++) {
		if (os_atomic_load(&t->slice[k], relaxed) == 0) {
			if ((pa[n] = lvm_take()) == 0) {
				ok = false;
				break;
			}
			n++;
		}
	}
	if (ok) {
		lck_spin_t *l = lvm_stripe_of(tbl);
		boolean_t s = lvm_lock(l);
		for (uint32_t k = 0; k < LVM_SLICES; k++) {
			if (t->slice[k] == 0) {
				if (n == 0) {
					ok = false;
					break;
				}
				t->slice[k] = (uint32_t)(pa[--n] >> 12);
			}
		}
		if (ok) {
			t->user = 0;
		}
		lvm_unlock(l, s);
	}
	while (n > 0) {
		lvm_put(pa[--n]);
	}
	return ok;
}

/* mirror the primary L3 table at KVA tbl (16 slices from the pool, filled under the stripe lock) */
static struct lvm_tbl *
lvm_table(vm_offset_t tbl, vm_map_address_t va)
{
	uint32_t sl[LVM_SLICES];
	uint32_t got = 0;
	struct lvm_tbl *t = lvm_find(tbl);

	if (t != NULL && os_atomic_load(&t->user, relaxed) && !lvm_unuser(t, tbl)) {
		lvm_missed();
		return NULL;
	}
''')
patch(S, '''		if (t != NULL && os_atomic_load(&t->live, acquire) == 0) {''', '''		if (t != NULL && (os_atomic_load(&t->live, acquire) == 0 || t->user)) {''')
patch(S, '''				if (t == NULL || os_atomic_load(&t->live, acquire) == 0) {''', '''				if (t == NULL || os_atomic_load(&t->live, acquire) == 0 || t->user) {''')
patch(S, '''		if (os_atomic_load(&lvm_tbls[h].key, acquire) == 0 || os_atomic_load(&lvm_tbls[h].live, relaxed) == 0) {''',
      '''		if (os_atomic_load(&lvm_tbls[h].key, acquire) == 0 || os_atomic_load(&lvm_tbls[h].live, relaxed) == 0 ||
		    lvm_tbls[h].user) {''')
# E cluster id
patch(S, '''				if (lv_mix_kpref != 0) {
					lv_mix_kpref_cluster = (int32_t)cl;
				}''', '''				if (lv_mix_kpref != 0) {
					lv_mix_kpref_cluster = (int32_t)cl;
				}
				if (is_e) {
					lv_mix_e_cluster = (int32_t)cl;         /* lavender (mk_mixuser.py) */
				}''')
patch(S, '''static uint32_t lvm_mode;               /* lv_mix */''', '''static uint32_t lvm_mode;               /* lv_mix */
int32_t lv_mix_e_cluster = -1;          /* lavender (mk_mixuser.py): the E (4 KiB) cluster */''')
# kernel abort on a user address: the user shadow
patch(S, '''bool
pmap_shadow_kfault(vm_offset_t va)
{
	if (lvm_root == NULL || (va >> 47) != 0x1ffffULL || !pmap_shadow_on_4k()) {''', '''bool pmap_shadow_ufill(pmap_t pmap, vm_map_address_t va);

bool
pmap_shadow_kfault(vm_offset_t va)
{
	if (lvm_root != NULL && ((va & 0x00ffffffffffffffULL) >> 47) == 0 && pmap_shadow_on_4k()) {
		thread_t th = current_thread();         /* lavender (mk_mixuser.py): copyio on a shadowed user map */
		if (th == THREAD_NULL || th->map == VM_MAP_NULL || th->map == kernel_map) {
			return false;
		}
		return pmap_shadow_ufill(th->map->pmap, va & 0x00ffffffffffffffULL);
	}
	if (lvm_root == NULL || (va >> 47) != 0x1ffffULL || !pmap_shadow_on_4k()) {''')
# vm_map_switch to a shadowed map: stay
patch(S, '''		return;
	}
	for (uint32_t i = 0; i < 4 && pmap_shadow_on_4k(); i++) {''', '''		return;
	}
	if (map != VM_MAP_NULL && map->pmap != PMAP_NULL && map->pmap->lv_sh != NULL) {
		return;                 /* lavender (mk_mixuser.py): a shadowed map is fine on a 4 KiB CPU */
	}
	for (uint32_t i = 0; i < 4 && pmap_shadow_on_4k(); i++) {''')

USER_C = r'''
/*
 * lavender (mk_mixuser.py): phase D - 4 KiB shadows of chosen processes' user tables, filled lazily.
 */
struct lvm_ush {
	pmap_t pmap;
	pmap_paddr_t root;              /* 4 KiB L0 */
	struct lvm_ush *next;
	uint32_t broken;                /* no memory / a looping fault: its threads leave E */
	uint32_t fills;
	char name[24];
};

uint32_t lv_mix_e;                      /* lv_mix_e: 0 kernel threads only (phase C), 1 the processes in lv_mix_tasks */
uint32_t lv_mix_epref = 1;              /* lv_mix_epref: their threads prefer E: 1 below default priority, 2 any (< RT) */
/* background daemons only (nothing the UI waits on: not runningboardd, cfprefsd, launchd, mediaserverd, CommCenter,
 * wifid, PosterBoard, Spotlight); boot-args are short on this phone, so the list lives here */
static char lvm_tasks[640] = "dasd,biomed,coreduetd,contextstored,duetexpertd,analyticsd,mobileassetd,ReportCrash,"
    "UserEventAgent,photoanalysisd,aggregated,chronod,nehelper,remindd,healthd,cloudd,homed,suggestd,identityservicesd,"
    "axassetsd,siriinferenced,searchpartyd,mediaanalysisd,triald,locationd";
static struct lvm_ush *lvm_ush_list;
static uint32_t lvm_ush_n, lvm_ush_total;
static uint64_t lvm_ufills, lvm_ufix, lvm_ubroken, lvm_unoslot, lvm_ufreed, lvm_ucleared, lvm_uloop;
static LCK_SPIN_DECLARE(lvm_ush_lock, &lvm_grp);
static struct {
	vm_offset_t va;
	uint32_t n;
} lvm_uf[MAX_CPUS];

static uint64_t lvm_tset;               /* lv_mix_tset: bit i = the i-th name of lv_mix_tasks (0 = all of them) */

static bool
lvm_task_listed(const char *name, unsigned len)
{
	const char *p = lvm_tasks;
	uint32_t idx = 0;

	if (name == NULL || len == 0) {
		return false;
	}
	while (*p != 0) {
		const char *q = p;
		while (*q != 0 && *q != ',') {
			q++;
		}
		size_t n = (size_t)(q - p);
		if ((n == 1 && *p == '*') || (n == len && strncmp(p, name, n) == 0)) {
			return lvm_tset == 0 || (idx < 64 && ((lvm_tset >> idx) & 1) != 0);
		}
		p = (*q != 0) ? q + 1 : q;
		idx++;
	}
	return false;
}

/* a 4 KiB table from the pool, waiting up to ~1 s for the mirror thread to refill it (thread context) */
static pmap_paddr_t
lvm_take_wait(void)
{
	pmap_paddr_t pa = lvm_take();

	for (uint32_t i = 0; pa == 0 && i < 100; i++) {
		thread_wakeup((event_t)&lvm_resync);
		assert_wait_timeout((event_t)&lvm_ush_n, THREAD_UNINT, 10, NSEC_PER_MSEC);
		(void)thread_block(THREAD_CONTINUE_NULL);
		pa = lvm_take();
	}
	return pa;
}

/* kern_exec.c: the new map of a process about to run `name` */
void pmap_shadow_exec(pmap_t pmap, const char *name, unsigned len);
void
pmap_shadow_exec(pmap_t pmap, const char *name, unsigned len)
{
	if (lvm_mode < 2 || lv_mix_e == 0 || pmap == PMAP_NULL || pmap == kernel_pmap || lvm_root == NULL ||
	    pmap->lv_sh != NULL || !lvm_task_listed(name, len)) {
		return;
	}
	pmap_paddr_t root = lvm_take_wait();
	if (root == 0) {
		printf("LVMIX user: no table for a shadow root\n");
		return;
	}
	struct lvm_ush *sh = kalloc_type(struct lvm_ush, Z_WAITOK | Z_ZERO);
	sh->pmap = pmap;
	sh->root = root;
	unsigned n = len < sizeof(sh->name) - 1 ? len : (unsigned)sizeof(sh->name) - 1;
	memcpy(sh->name, name, n);
	sh->name[n] = 0;
	boolean_t s = lvm_lock(&lvm_ush_lock);
	sh->next = lvm_ush_list;
	lvm_ush_list = sh;
	lvm_ush_n++;
	uint32_t total = ++lvm_ush_total;
	lvm_unlock(&lvm_ush_lock, s);
	os_atomic_store(&lv_mix_ush_ever, 1, seq_cst);
	os_atomic_store(&pmap->lv_sh, sh, release);
	if (total <= 32) {
		printf("LVMIX user: %s has a 4 KiB shadow (root 0x%llx), may run on E\n", sh->name, (uint64_t)root);
	}
}

/* scheduler gate (sched_clutch.c): may this thread run on a 4 KiB CPU? */
bool pmap_shadow_thread_ok(thread_t th);
bool
pmap_shadow_thread_ok(thread_t th)
{
	vm_map_t map = th->map;

	if (map == kernel_map) {
		return true;
	}
	if (map == VM_MAP_NULL || map->pmap == PMAP_NULL) {
		return false;
	}
	struct lvm_ush *sh = os_atomic_load(&map->pmap->lv_sh, relaxed);
	return sh != NULL && sh->broken == 0;
}

/* pmap_switch_user_ttb on a 4 KiB CPU: the shadow root, 0 = none */
pmap_paddr_t
pmap_shadow_user_root(pmap_t pmap)
{
	struct lvm_ush *sh = os_atomic_load(&pmap->lv_sh, acquire);

	return (sh != NULL && sh->broken == 0) ? sh->root : 0;
}

/* upper lock held: the shadow's L2 table of the GiB at va (made from the pool if create) */
static tt_entry_t *
lvm_u_l2(struct lvm_ush *sh, vm_map_address_t va, bool create)
{
	tt_entry_t *e0 = lvm_kva(sh->root) + ((va >> 39) & 0xff);
	tt_entry_t v0 = lvm_rd(e0);

	if ((v0 & ARM_TTE_VALID) == 0) {
		pmap_paddr_t pa;
		if (!create || (pa = lvm_take()) == 0) {
			return NULL;
		}
		v0 = pa | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
		__builtin_arm_dmb(DMB_ISHST);
		*e0 = v0;
	}
	tt_entry_t *e1 = lvm_kva(v0 & ARM_TTE_TABLE_MASK) + ((va >> 30) & 0x1ff);
	tt_entry_t v1 = lvm_rd(e1);
	if ((v1 & ARM_TTE_VALID) == 0) {
		pmap_paddr_t pa;
		if (!create || (pa = lvm_take()) == 0) {
			return NULL;
		}
		v1 = pa | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
		__builtin_arm_dmb(DMB_ISHST);
		*e1 = v1;
	}
	return lvm_kva(v1 & ARM_TTE_TABLE_MASK);
}

/* 1 = va maps now, 0 = the primary has no leaf there (vm_fault), -1 = no pool, -2 = no slot */
static int
lvm_ufill_once(pmap_t pmap, struct lvm_ush *sh, vm_map_address_t va)
{
	int ret = 0;
	pmap_paddr_t spa = 0;
	bool fixed = false, bbm = false;

	pmap_lock(pmap, PMAP_LOCK_SHARED);
	tt_entry_t l1e = lvm_rd(&pmap->tte[(va >> 36) & (LVM_P_N - 1)]);
	if (!LVM_IS_TABLE(l1e)) {
		goto out;
	}
	tt_entry_t e = lvm_rd(lvm_kva(l1e & ARM_TTE_TABLE_MASK) + ((va >> 25) & (LVM_P_N - 1)));
	if (!LVM_IS_TABLE(e)) {
		goto out;
	}
	vm_offset_t tbl = phystokv(e & ARM_TTE_TABLE_MASK);
	const pt_entry_t *pt = (const pt_entry_t *)tbl;
	uint32_t k = (uint32_t)((va >> 21) & (LVM_SLICES - 1));
	uint32_t i = (uint32_t)((va >> 14) & (LVM_P_N - 1));
	struct lvm_tbl *t = lvm_find(tbl);
	if (t == NULL || os_atomic_load(&t->slice[k], relaxed) == 0) {
		if ((spa = lvm_take()) == 0) {
			ret = -1;
			goto out;
		}
	}
	lck_spin_t *l = lvm_stripe_of(tbl);
	boolean_t s = lvm_lock(l);
	if (t == NULL) {
		t = lvm_find(tbl);
	}
	if (t == NULL) {
		uint32_t z[LVM_SLICES] = { 0 };
		t = lvm_insert(tbl, va & ~(LVM_L2_SIZE - 1), z, 1);
		if (t == NULL) {
			lvm_unlock(l, s);
			os_atomic_inc(&lvm_unoslot, relaxed);
			ret = -2;
			goto out;
		}
	}
	if (t->slice[k] == 0) {
		tt_entry_t *m = lvm_kva(spa);
		for (uint32_t j = 0; j < LVM_PER_SLICE; j++) {
			pt_entry_t p = lvm_rd(&pt[k * LVM_PER_SLICE + j]);
			for (uint32_t n = 0; n < 4; n++) {
				m[j * 4 + n] = lvm_leaf(p, n);
			}
		}
		__builtin_arm_dmb(DMB_ISHST);
		os_atomic_store(&t->slice[k], (uint32_t)(spa >> 12), release);
		spa = 0;
		t->va = va & ~(LVM_L2_SIZE - 1);
	} else {
		/* the slice exists: the 4 leaves of va as the primary has them (a missed write would loop the fault) */
		tt_entry_t *m = lvm_kva((pmap_paddr_t)t->slice[k] << 12) + (i % LVM_PER_SLICE) * 4;
		pt_entry_t p = lvm_rd(&pt[i]);
		for (uint32_t n = 0; n < 4; n++) {
			tt_entry_t v = lvm_leaf(p, n), o = lvm_rd(&m[n]);
			if (o != v) {
				bbm = bbm || ((o & ARM_PTE_TYPE_VALID) == ARM_PTE_TYPE_VALID);
				m[n] = v;
				fixed = true;
			}
		}
	}
	bool leaf = (lvm_rd(&pt[i]) & ARM_PTE_TYPE_VALID) == ARM_PTE_TYPE_VALID;
	uint32_t slice = t->slice[k];
	lvm_unlock(l, s);
	if (fixed) {
		os_atomic_inc(&lvm_ufix, relaxed);
	}

	s = lvm_lock(&lvm_upper_lock);
	tt_entry_t *m2 = lvm_u_l2(sh, va, true);
	if (m2 == NULL) {
		lvm_unlock(&lvm_upper_lock, s);
		ret = -1;
		goto out;
	}
	uint32_t idx = (uint32_t)((va >> 21) & 0x1ff);
	tt_entry_t want = ((uint64_t)slice << 12) | (e & LVM_TBL_ATTR) | ARM_TTE_TYPE_TABLE | ARM_TTE_VALID;
	tt_entry_t old = lvm_rd(&m2[idx]);
	bool relink = false;
	if (old != want) {
		if (old & ARM_TTE_VALID) {
			m2[idx] = 0;            /* another table: break before make */
			relink = true;
		} else {
			m2[idx] = want;
		}
	}
	lvm_unlock(&lvm_upper_lock, s);
	if (relink || bbm) {
		__builtin_arm_dsb(DSB_ISH);
		flush_mmu_tlb_asid_async((uint64_t)pmap->hw_asid << TLBI_ASID_SHIFT);
		sync_tlb_flush();
	}
	if (relink) {
		s = lvm_lock(&lvm_upper_lock);
		m2[idx] = want;
		lvm_unlock(&lvm_upper_lock, s);
	}
	__builtin_arm_dsb(DSB_ISH);
	os_atomic_inc(&lvm_ufills, relaxed);
	sh->fills++;
	ret = leaf ? 1 : 0;
out:
	pmap_unlock(pmap, PMAP_LOCK_SHARED);
	if (spa != 0) {
		lvm_put(spa);
	}
	return ret;
}

/* sleh: a translation fault on a user address on a 4 KiB CPU. true = retry the access */
bool
pmap_shadow_ufill(pmap_t pmap, vm_map_address_t va)
{
	struct lvm_ush *sh = (pmap != PMAP_NULL) ? os_atomic_load(&pmap->lv_sh, acquire) : NULL;

	if (sh == NULL || sh->broken || (va >> 47) != 0 || !pmap_shadow_on_4k()) {
		return false;
	}
	/* a page the shadow maps (fill said so) that faults again 16 times in a row on this CPU: something is wrong */
	int c = cpu_number();
	vm_offset_t pg = va & ~(vm_offset_t)0xfff;
	if (c >= 0 && c < MAX_CPUS && lvm_uf[c].va == pg && lvm_uf[c].n >= 16) {
		lvm_uf[c].n = 0;
		lvm_uf[c].va = 0;
		os_atomic_inc(&lvm_uloop, relaxed);
		if (os_atomic_load(&lvm_uloop, relaxed) <= 8) {
			printf("LVMIX user: %s: va 0x%llx faults again and again on cpu%d with the shadow filled\n", sh->name,
			    (uint64_t)va, c);
		}
		goto broken;
	}
	for (uint32_t a = 0; a < 3; a++) {
		int r = lvm_ufill_once(pmap, sh, va);
		if (r >= 0) {
			if (c >= 0 && c < MAX_CPUS) {
				if (r == 1 && lvm_uf[c].va == pg) {
					lvm_uf[c].n++;
				} else {
					lvm_uf[c].va = (r == 1) ? pg : 0;
					lvm_uf[c].n = (r == 1) ? 1 : 0;
				}
			}
			return r == 1;
		}
		if (r == -2) {
			break;
		}
		thread_wakeup((event_t)&lvm_resync);
		if (get_preemption_level() != 0 || !ml_get_interrupts_enabled()) {
			break;
		}
		assert_wait_timeout((event_t)&lvm_ush_n, THREAD_UNINT, 5, NSEC_PER_MSEC);
		(void)thread_block(THREAD_CONTINUE_NULL);
		if (!pmap_shadow_on_4k()) {
			return true;            /* moved to a 16 KiB CPU meanwhile: retry the access there */
		}
	}
broken:
	if (!sh->broken) {
		sh->broken = 1;
		if (os_atomic_inc_orig(&lvm_ubroken, relaxed) < 8) {
			printf("LVMIX user: %s leaves E (shadow broken)\n", sh->name);
		}
	}
	ast_on(AST_PREEMPT | AST_URGENT);
	return false;
}

/* pmap_tte_remove / pmap_unnest / pmap_unmap_commpage: the primary's entries for [start, end) went (pmap locked,
 * the caller's TLB flush follows) */
void
pmap_shadow_uclear(pmap_t pmap, vm_map_address_t start, vm_map_address_t end)
{
	struct lvm_ush *sh = os_atomic_load(&pmap->lv_sh, acquire);
	uint32_t n = 0;

	if (sh == NULL || end <= start) {
		return;
	}
	start &= ~(vm_map_address_t)((1ULL << 21) - 1);
	boolean_t s = lvm_lock(&lvm_upper_lock);
	for (vm_map_address_t va = start; va < end && va < (1ULL << 47);) {
		vm_map_address_t gnext = (va | ((1ULL << 30) - 1)) + 1;
		tt_entry_t *m2 = lvm_u_l2(sh, va, false);
		if (m2 == NULL) {
			va = gnext;
			continue;
		}
		for (; va < end && va < gnext; va += (1ULL << 21)) {
			uint32_t idx = (uint32_t)((va >> 21) & 0x1ff);
			if (m2[idx] != 0) {
				m2[idx] = 0;
				n++;
			}
		}
	}
	lvm_unlock(&lvm_upper_lock, s);
	if (n != 0) {
		os_atomic_add(&lvm_ucleared, n, relaxed);
	}
}

/* pmap_tt_deallocate: a leaf table is freed - its user slices back to the pool (after a full TLB flush) */
void
pmap_shadow_utable_freed(vm_offset_t tbl)
{
	struct lvm_tbl *t = lvm_find(tbl);
	pmap_paddr_t pa[LVM_SLICES];
	uint32_t n = 0;

	if (t == NULL || !t->user) {
		return;
	}
	lck_spin_t *l = lvm_stripe_of(tbl);
	boolean_t s = lvm_lock(l);
	for (uint32_t k = 0; k < LVM_SLICES; k++) {
		if (t->slice[k] != 0) {
			pa[n++] = (pmap_paddr_t)t->slice[k] << 12;
			t->slice[k] = 0;
		}
	}
	lvm_unlock(l, s);
	if (n == 0) {
		return;
	}
	for (uint32_t j = 0; j < n; j++) {
		bzero(lvm_kva(pa[j]), LVM_T4K);
	}
	__builtin_arm_dsb(DSB_ISH);
	flush_mmu_tlb();                /* a 4 KiB CPU may still walk through them */
	for (uint32_t j = 0; j < n; j++) {
		lvm_put(pa[j]);
	}
	os_atomic_add(&lvm_ufreed, n, relaxed);
}

/* pmap_destroy after its ASID flush: the shadow's own tables back to the pool */
void
pmap_shadow_pmap_destroy(pmap_t pmap)
{
	struct lvm_ush *sh = os_atomic_xchg(&pmap->lv_sh, NULL, acq_rel);

	if (sh == NULL) {
		return;
	}
	boolean_t s = lvm_lock(&lvm_ush_lock);
	for (struct lvm_ush **pp = &lvm_ush_list; *pp != NULL; pp = &(*pp)->next) {
		if (*pp == sh) {
			*pp = sh->next;
			lvm_ush_n--;
			break;
		}
	}
	lvm_unlock(&lvm_ush_lock, s);
	flush_mmu_tlb();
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
				lvm_put(v1 & ARM_TTE_TABLE_MASK);
			}
		}
		bzero(l1, LVM_T4K);
		lvm_put(v0 & ARM_TTE_TABLE_MASK);
	}
	bzero(l0, LVM_T4K);
	lvm_put(sh->root);
	kfree_type(struct lvm_ush, sh);
}

/* user slices against their primary leaves; shadow links against the primary L2 entries */
static uint64_t
lvm_ucheck(uint64_t *slots, uint64_t *slices, uint64_t *links, uint64_t *first)
{
	uint64_t bad = 0;

	*slots = *slices = *links = 0;
	for (uint32_t h = 0; h < lvm_nslots; h++) {
		struct lvm_tbl *t = &lvm_tbls[h];
		uint64_t key = os_atomic_load(&t->key, acquire);
		if (key == 0 || !t->user) {
			continue;
		}
		(*slots)++;
		lck_spin_t *l = lvm_stripe_of((vm_offset_t)key);
		boolean_t s = lvm_lock(l);
		for (uint32_t k = 0; k < LVM_SLICES; k++) {
			if (t->slice[k] == 0) {
				continue;
			}
			(*slices)++;
			const pt_entry_t *pt = (const pt_entry_t *)key + k * LVM_PER_SLICE;
			const tt_entry_t *m = lvm_kva((pmap_paddr_t)t->slice[k] << 12);
			for (uint32_t j = 0; j < LVM_PER_SLICE; j++) {
				pt_entry_t p = lvm_rd(&pt[j]);
				for (uint32_t n = 0; n < 4; n++) {
					if (lvm_rd(&m[j * 4 + n]) != lvm_leaf(p, n)) {
						if (bad++ == 0 && *first == 0) {
							*first = t->va + (uint64_t)(k * LVM_PER_SLICE + j) * ARM_PGBYTES;
						}
						break;
					}
				}
			}
		}
		lvm_unlock(l, s);
	}
	boolean_t s = lvm_lock(&lvm_ush_lock);
	for (struct lvm_ush *sh = lvm_ush_list; sh != NULL; sh = sh->next) {
		const tt_entry_t *ptte = os_atomic_load(&sh->pmap->tte, relaxed);
		if (ptte == NULL) {
			continue;               /* (pmap_destroy has freed its root already) */
		}
		const tt_entry_t *l0 = lvm_kva(sh->root);
		for (uint32_t a = 0; a < 256; a++) {
			tt_entry_t v0 = lvm_rd(&l0[a]);
			if ((v0 & ARM_TTE_VALID) == 0) {
				continue;
			}
			const tt_entry_t *l1 = lvm_kva(v0 & ARM_TTE_TABLE_MASK);
			for (uint32_t b = 0; b < 512; b++) {
				tt_entry_t v1 = lvm_rd(&l1[b]);
				if ((v1 & ARM_TTE_VALID) == 0) {
					continue;
				}
				const tt_entry_t *l2 = lvm_kva(v1 & ARM_TTE_TABLE_MASK);
				for (uint32_t c = 0; c < 512; c++) {
					tt_entry_t v2 = lvm_rd(&l2[c]);
					if ((v2 & ARM_TTE_VALID) == 0) {
						continue;
					}
					(*links)++;
					vm_map_address_t va = ((uint64_t)a << 39) | ((uint64_t)b << 30) | ((uint64_t)c << 21);
					tt_entry_t p1 = lvm_rd(&ptte[(va >> 36) & (LVM_P_N - 1)]);
					tt_entry_t p2 = LVM_IS_TABLE(p1) ? lvm_rd(lvm_kva(p1 & ARM_TTE_TABLE_MASK) + ((va >> 25) & (LVM_P_N - 1))) : 0;
					const struct lvm_tbl *t = LVM_IS_TABLE(p2) ? lvm_find(phystokv(p2 & ARM_TTE_TABLE_MASK)) : NULL;
					uint32_t want = (t != NULL) ? t->slice[(va >> 21) & (LVM_SLICES - 1)] : 0;
					if (want == 0 || (v2 & ARM_TTE_TABLE_MASK) != ((pmap_paddr_t)want << 12)) {
						if (bad++ == 0 && *first == 0) {
							*first = va;
						}
					}
				}
			}
		}
	}
	lvm_unlock(&lvm_ush_lock, s);
	return bad;
}

static void
lvm_uverify(void)
{
	uint64_t slots, slices, links, first = 0, bad;

	if (os_atomic_load(&lv_mix_ush_ever, relaxed) == 0) {
		return;
	}
	bad = lvm_ucheck(&slots, &slices, &links, &first);
	if (bad != 0) {
		delay(100);
		first = 0;
		bad = lvm_ucheck(&slots, &slices, &links, &first);
	}
	printf("LVMIX user: shadows %u (%u made), slots %llu, slices %llu, links %llu, fills %llu, fixed %llu, cleared %llu, "
	    "freed %llu, broken %llu (loops %llu, no slot %llu), bad %llu (first va 0x%llx), pool %u\n",
	    lvm_ush_n, lvm_ush_total, slots, slices, links, os_atomic_load(&lvm_ufills, relaxed),
	    os_atomic_load(&lvm_ufix, relaxed), os_atomic_load(&lvm_ucleared, relaxed), os_atomic_load(&lvm_ufreed, relaxed),
	    os_atomic_load(&lvm_ubroken, relaxed), os_atomic_load(&lvm_uloop, relaxed), os_atomic_load(&lvm_unoslot, relaxed),
	    bad, first, os_atomic_load(&lvm_pool_n, relaxed));
}
#endif /* TOPAZ_MIXED */

static void __dead2
lvm_thread('''
patch(S, '''#endif /* TOPAZ_MIXED */

static void __dead2
lvm_thread(''', USER_C)
patch(S, '''			lvm_mix_at_all();
#endif''', '''			lvm_mix_at_all();
			lvm_uverify();                  /* lavender (mk_mixuser.py) */
#endif''')
patch(S, '''		(void)PE_parse_boot_argn("lv_mix_kpref", &lv_mix_kpref, sizeof(lv_mix_kpref));''', '''		(void)PE_parse_boot_argn("lv_mix_kpref", &lv_mix_kpref, sizeof(lv_mix_kpref));
		(void)PE_parse_boot_argn("lv_mix_e", &lv_mix_e, sizeof(lv_mix_e));            /* lavender (mk_mixuser.py) */
		(void)PE_parse_boot_argn("lv_mix_epref", &lv_mix_epref, sizeof(lv_mix_epref));
		(void)PE_parse_boot_arg_str("lv_mix_tasks", lvm_tasks, sizeof(lvm_tasks));
		(void)PE_parse_boot_argn("lv_mix_tset", &lvm_tset, sizeof(lvm_tset));
		if (lv_mix_e != 0) {
			lvm_nslots = 16384;     /* user slots stay by table address (lv_mix_slots overrides) */
			lvm_pool_target = 512;
		}''')

H = f'{tree}/osfmk/arm/pmap/pmap.h'
patch(H, '''#define PMAP_TYPE_NESTED 3 /* pmap nested within another pmap */
	uint8_t type;
};''', '''#define PMAP_TYPE_NESTED 3 /* pmap nested within another pmap */
	uint8_t type;
#if defined(TOPAZ_MIXED)
	struct lvm_ush *lv_sh;  /* lavender (mk_mixuser.py): 4 KiB shadow of the user tables (pmap_shadow.c), NULL = none */
#endif
};''')
patch(H, '''extern void pmap_shadow_request_resync(void);
#endif /* __ARM_16K_PG__ */''', '''extern void pmap_shadow_request_resync(void);
extern uint32_t lv_mix_ush_ever;
#endif /* __ARM_16K_PG__ */''')
patch(H, '''extern void pmap_shadow_map_switch(vm_map_t map);
#endif /* TOPAZ_MIXED */''', '''extern void pmap_shadow_map_switch(vm_map_t map);
/* lavender (mk_mixuser.py): phase D, user shadows */
extern bool pmap_shadow_ufill(pmap_t pmap, vm_map_address_t va);
extern void pmap_shadow_uclear(pmap_t pmap, vm_map_address_t start, vm_map_address_t end);
extern void pmap_shadow_utable_freed(vm_offset_t tbl);
extern void pmap_shadow_pmap_destroy(pmap_t pmap);
extern pmap_paddr_t pmap_shadow_user_root(pmap_t pmap);
#endif /* TOPAZ_MIXED */''')

P = f'{tree}/osfmk/arm/pmap/pmap.c'
patch(P, '''	if (wired) {
		*ptep |= ARM_PTE_WIRED;
	} else {
		*ptep &= ~ARM_PTE_WIRED;
	}
''', '''	if (wired) {
		*ptep |= ARM_PTE_WIRED;
	} else {
		*ptep &= ~ARM_PTE_WIRED;
	}
#if __ARM_16K_PG__
	if (__improbable(lv_mix_live)) {
		pmap_shadow_kpte_written(ptep);         /* lavender (mk_mixuser.py): the software wired bit too (verify) */
	}
#endif
''')
patch(P, '''		if (__improbable(lv_mix_live) && success && pmap == kernel_pmap) {''',
      '''		if (__improbable(lv_mix_live) && success && (pmap == kernel_pmap || lv_mix_ush_ever)) {    /* (mk_mixuser.py: user too) */''')
patch(P, '''	if (__improbable(lv_mix_live) && pmap == kernel_pmap) {
		pmap_shadow_request_resync();           /* lavender (mk_mixmirror.py): kernel tables are never removed */
	}
#endif''', '''	if (__improbable(lv_mix_live) && pmap == kernel_pmap) {
		pmap_shadow_request_resync();           /* lavender (mk_mixmirror.py): kernel tables are never removed */
	}
#endif
#if defined(TOPAZ_MIXED)
	if (__improbable(pmap->lv_sh != NULL) && va_end > va_start) {
		/* lavender (mk_mixuser.py): everything the entry covered (pmap_trim passes one page as the range) */
		vm_map_address_t lv_span = (level == PMAP_TT_L1_LEVEL) ? ARM_TT_L1_SIZE : ARM_TT_L2_SIZE;
		vm_map_address_t lv_s = va_start & ~(lv_span - 1);
		pmap_shadow_uclear(pmap, lv_s, (va_end > lv_s + lv_span) ? va_end : lv_s + lv_span);
	}
#endif''')
patch(P, '''	pmap_lock(pmap, PMAP_LOCK_EXCLUSIVE);

	ptdp = ptep_get_ptd(ttp);
	ptd_info = ptd_get_info(ptdp, ttp);

	ptdp->va[ptd_get_index(ptdp, ttp)] = (vm_offset_t)-1;''', '''	pmap_lock(pmap, PMAP_LOCK_EXCLUSIVE);

#if defined(TOPAZ_MIXED)
	if (__improbable(lv_mix_ush_ever) && level == PMAP_TT_L3_LEVEL) {
		pmap_shadow_utable_freed((vm_offset_t)ttp);     /* lavender (mk_mixuser.py) */
	}
#endif
	ptdp = ptep_get_ptd(ttp);
	ptd_info = ptd_get_info(ptdp, ttp);

	ptdp->va[ptd_get_index(ptdp, ttp)] = (vm_offset_t)-1;''')
patch(P, '''	FLUSH_PTE_STRONG();
	PMAP_UPDATE_TLBS(grand, start, addr, false, false);''', '''#if defined(TOPAZ_MIXED)
	if (__improbable(grand->lv_sh != NULL)) {
		pmap_shadow_uclear(grand, start, addr);         /* lavender (mk_mixuser.py) */
	}
#endif
	FLUSH_PTE_STRONG();
	PMAP_UPDATE_TLBS(grand, start, addr, false, false);''')
patch(P, '''	*ttep = ARM_TTE_EMPTY;
	FLUSH_PTE_STRONG();

	flush_mmu_tlb_region_asid_async(commpage_vaddr, PAGE_SIZE, pmap, false);''', '''	*ttep = ARM_TTE_EMPTY;
#if defined(TOPAZ_MIXED)
	if (__improbable(pmap->lv_sh != NULL)) {
		vm_map_address_t lv_cs = commpage_vaddr & ~((vm_map_address_t)ARM_TT_L2_SIZE - 1);
		pmap_shadow_uclear(pmap, lv_cs, lv_cs + ARM_TT_L2_SIZE);   /* lavender (mk_mixuser.py) */
	}
#endif
	FLUSH_PTE_STRONG();

	flush_mmu_tlb_region_asid_async(commpage_vaddr, PAGE_SIZE, pmap, false);''')
patch(P, '''	pmap_check_ledgers(pmap);

	if (pmap->nested_region_asid_bitmap) {''', '''#if defined(TOPAZ_MIXED)
	pmap_shadow_pmap_destroy(pmap);                 /* lavender (mk_mixuser.py): after the ASID flush */
#endif
	pmap_check_ledgers(pmap);

	if (pmap->nested_region_asid_bitmap) {''')
patch(P, '''	p->type = PMAP_TYPE_USER;
''', '''	p->type = PMAP_TYPE_USER;
#if defined(TOPAZ_MIXED)
	p->lv_sh = NULL;                                /* lavender (mk_mixuser.py) */
#endif
''')
patch(P, '''	if (__improbable(lv_mix_4k_active) && pmap == kernel_pmap) {
		/* lavender (mk_mixcore.py): a CPU walks the 4 KiB mirror - one TLBI per 4 KiB, threshold in 4 KiB steps */
		vm_offset_t s16 = va & ~(vm_offset_t)(ARM_PGBYTES - 1);
		vm_offset_t e16 = (va + length + ARM_PGBYTES - 1) & ~(vm_offset_t)(ARM_PGBYTES - 1);
		if (lv_mix_tlbi || ((e16 - s16) >> 12) > ARM64_FULL_TLB_FLUSH_THRESHOLD) {
			flush_mmu_tlb_async();
		} else {''', '''	if (__improbable(lv_mix_4k_active) && (pmap == kernel_pmap || pmap->lv_sh != NULL ||
	    (pmap->type == PMAP_TYPE_NESTED && lv_mix_ush_ever))) {
		/* lavender (mk_mixcore.py): a CPU walks the 4 KiB mirror - one TLBI per 4 KiB, threshold in 4 KiB steps;
		 * (mk_mixuser.py) the same for a pmap with a 4 KiB shadow and for the nested ones they link */
		vm_offset_t s16 = va & ~(vm_offset_t)(ARM_PGBYTES - 1);
		vm_offset_t e16 = (va + length + ARM_PGBYTES - 1) & ~(vm_offset_t)(ARM_PGBYTES - 1);
		if (lv_mix_tlbi || ((e16 - s16) >> 12) > ARM64_FULL_TLB_FLUSH_THRESHOLD) {
			if (pmap == kernel_pmap || pmap->type == PMAP_TYPE_NESTED) {
				flush_mmu_tlb_async();
			} else {
				flush_mmu_tlb_asid_async((uint64_t)asid << TLBI_ASID_SHIFT);
			}
		} else if (pmap->type == PMAP_TYPE_NESTED) {
			flush_mmu_tlb_allentries_async(tlbi_asid(asid) | tlbi_addr(s16), tlbi_asid(asid) | tlbi_addr(e16), 4096,
			    last_level_only);
		} else {''')
patch(P, '''#if defined(TOPAZ_MIXED)
	if (__improbable(lv_mix_4k_active) && pmap != kernel_pmap && pmap_shadow_on_4k()) {
		pmap_shadow_user_blocked();     /* lavender (mk_mixcore.py): no 16 KiB user table in a 4 KiB CPU's TTBR0 */
		pmap = kernel_pmap;
	}
#endif''', '''#if defined(TOPAZ_MIXED)
	pmap_paddr_t lv_ttb = 0;
	if (__improbable(lv_mix_4k_active) && pmap != kernel_pmap && pmap_shadow_on_4k()) {
		lv_ttb = pmap_shadow_user_root(pmap);   /* lavender (mk_mixuser.py): its 4 KiB shadow, if it has one */
		if (lv_ttb == 0) {
			pmap_shadow_user_blocked();     /* lavender (mk_mixcore.py): no 16 KiB user table in a 4 KiB CPU's TTBR0 */
			pmap = kernel_pmap;
		}
	}
#endif''')
patch(P, '''	if (pmap != kernel_pmap) {
		set_mmu_ttb((pmap->ttep & TTBR_BADDR_MASK) | (((uint64_t)pmap->hw_asid) << TTBR_ASID_SHIFT));''', '''	if (pmap != kernel_pmap) {
#if defined(TOPAZ_MIXED)
		if (lv_ttb != 0) {
			set_mmu_ttb((lv_ttb & TTBR_BADDR_MASK) | (((uint64_t)pmap->hw_asid) << TTBR_ASID_SHIFT));
		} else
#endif
		set_mmu_ttb((pmap->ttep & TTBR_BADDR_MASK) | (((uint64_t)pmap->hw_asid) << TTBR_ASID_SHIFT));''')

L = f'{tree}/osfmk/arm64/sleh.c'
patch(L, '''		if (!(fault_type & VM_PROT_EXECUTE)) {
			vm_fault_addr = tbi_clear(fault_addr);
		}

		/* check to see if it is just a pmap ref/modify fault */
		if (!is_translation_fault(fault_code)) {
			result = arm_fast_fault(map->pmap,
			    vm_fault_addr,
			    fault_type, (fault_code == FSC_ACCESS_FLAG_FAULT_L3), TRUE);
		}''', '''		if (!(fault_type & VM_PROT_EXECUTE)) {
			vm_fault_addr = tbi_clear(fault_addr);
		}

#if defined(TOPAZ_MIXED)
		/* lavender (mk_mixuser.py): on a 4 KiB CPU the shadow may only lack this 2 MiB slice */
		if (__improbable(lv_mix_4k_active) && is_translation_fault(fault_code) &&
		    pmap_shadow_ufill(map->pmap, vm_fault_addr)) {
			if (thread->t_rr_state.trr_fault_state != TRR_FAULT_NONE) {
				thread_reset_pcs_done_faulting(thread);
			}
			return;
		}
#endif

		/* check to see if it is just a pmap ref/modify fault */
		if (!is_translation_fault(fault_code)) {
			result = arm_fast_fault(map->pmap,
			    vm_fault_addr,
			    fault_type, (fault_code == FSC_ACCESS_FLAG_FAULT_L3), TRUE);
		}''')

C = f'{tree}/osfmk/kern/sched_clutch.c'
patch(C, '''extern int32_t lv_mix_kpref_cluster;
extern uint32_t lv_mix_kpref;
extern vm_map_t kernel_map;
''', '''extern int32_t lv_mix_kpref_cluster;
extern uint32_t lv_mix_kpref;
extern vm_map_t kernel_map;
extern int32_t lv_mix_e_cluster;                /* lavender (mk_mixuser.py) */
extern uint32_t lv_mix_epref;
extern bool pmap_shadow_thread_ok(thread_t th);
''')
patch(C, '''	return lv_mix_pset_4k(pset) && thread->map != kernel_map;''',
      '''	return lv_mix_pset_4k(pset) && thread->map != kernel_map && !pmap_shadow_thread_ok(thread);  /* (mk_mixuser.py) */''')
patch(C, '''		return (uint32_t)lv_mix_kpref_cluster;  /* lavender (mk_mixcore.py) */
	}''', '''		return (uint32_t)lv_mix_kpref_cluster;  /* lavender (mk_mixcore.py) */
	}
	if (__improbable(lv_mix_e_cluster >= 0) && lv_mix_epref != 0 && thread->map != kernel_map &&
	    thread->sched_pri < (lv_mix_epref >= 2 ? BASEPRI_RTQUEUES : BASEPRI_DEFAULT) && pmap_shadow_thread_ok(thread)) {
		/* lavender (mk_mixuser.py): a shadowed daemon prefers E while it runs below default priority (UT / BG, not
		 * boosted); boosted by the UI (XPC importance, a lock the UI waits on) it goes where Edge puts it (ab2-ab6:
		 * with every priority on E the home screen right after boot lost 10 %) */
		return (uint32_t)lv_mix_e_cluster;
	}''')

X = f'{tree}/bsd/kern/kern_exec.c'
patch(X, '''	/* Switch to target task's map to copy out strings */
	old_map = vm_map_switch(get_task_map(task));''', '''#if defined(TOPAZ_MIXED)
	{
		/* lavender (mk_mixuser.py): a process in lv_mix_tasks gets a 4 KiB shadow (may run on Silver) */
		extern void pmap_shadow_exec(pmap_t pmap, const char *name, unsigned len);
		extern pmap_t get_task_pmap(task_t);
		pmap_shadow_exec(get_task_pmap(task), imgp->ip_ndp->ni_cnd.cn_nameptr, (unsigned)imgp->ip_ndp->ni_cnd.cn_namelen);
	}
#endif
	/* Switch to target task's map to copy out strings */
	old_map = vm_map_switch(get_task_map(task));''')
print('ok')
