"""lavender: the 4 KiB mirror gives the slots of freed user tables back (patch 1545).

The Silver cores walk 4 KiB copies of the page tables (pmap_shadow.c). Each copied L3 table has a slot in a hash of 16384, at most
half of them used. The slot of a program's table stayed taken after the program was gone: only its slices went back. Every program
ever started cost slots, and with 8192 taken no new kernel table was copied either: a kernel thread on a Silver core that touched
new kernel memory took the same translation fault for ever, at 100 % of a core, and the system stood still (runs man1 and fza: after
about 10 minutes, since mediaserverd was restarted every 12 s; without that it would have taken hours).

- The hash is a table of chains now. A freed user table's slot leaves its chain and goes to a free list. Readers take no lock: a slot
  keeps its link until it is used again, and a counter that moves before that makes a reader which found nothing look again.
- A user table cannot take the last 1024 slots: they are the kernel's.

usage: python mk_mixslots.py XNU_TREE (after mk_mixtrim.py)
"""
import sys

p = sys.argv[1] + '/osfmk/arm/pmap/pmap_shadow.c'
s = open(p, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''	uint64_t va;                    /* the 32 MiB the primary table maps (mk_mixcore.py: AT self-check) */
};
''', '''	uint64_t va;                    /* the 32 MiB the primary table maps (mk_mixcore.py: AT self-check) */
	uint32_t next;                  /* (mk_mixslots.py) its chain: slot number + 1, 0 = the last; kept until the slot is used again */
	uint32_t fnext;                 /* ... and the free list's */
};
''')
sub('''static uint32_t lvm_ntbls;
''', '''static uint32_t lvm_ntbls;
/* lavender (mk_mixslots.py): chains, the free list, slots never used yet (under lvm_hash_lock); lvm_hseq: slots used again */
static uint32_t *lvm_head, lvm_sfree, lvm_sused, lvm_hseq;
static uint64_t lvm_sback;
#define LVM_KSLOTS      1024u           /* slots only a kernel table may take */
''')
a = s.index('/* lock-free: slots are never removed, the key is published after the slices */')
b = s.index('static pmap_paddr_t\nlvm_take(void)')
s = s[:a] + '''/* lock-free: the key is published after the slices; see mk_mixslots.py */
static struct lvm_tbl *
lvm_find(vm_offset_t tbl)
{
	const uint32_t h = lvm_hash(tbl) & (lvm_nslots - 1);

	for (;;) {
		const uint32_t seq = os_atomic_load(&lvm_hseq, acquire);
		uint32_t i = os_atomic_load(&lvm_head[h], acquire), n = 0;

		for (; i != 0 && n <= lvm_nslots; n++) {
			struct lvm_tbl *t = &lvm_tbls[i - 1];
			if (os_atomic_load(&t->key, acquire) == (uint64_t)tbl) {
				return t;
			}
			i = os_atomic_load(&t->next, acquire);
		}
		os_atomic_thread_fence(acquire);
		if (os_atomic_load(&lvm_hseq, relaxed) == seq) {
			return NULL;
		}
	}
}

/* stripe lock of tbl held, tbl not in the hash */
static struct lvm_tbl *
lvm_insert(vm_offset_t tbl, vm_map_address_t va, const uint32_t *slice, uint32_t user)
{
	struct lvm_tbl *t = NULL;

	lck_spin_lock(&lvm_hash_lock);
	if (lvm_ntbls < lvm_nslots - (user ? LVM_KSLOTS : 0)) {
		const uint32_t h = lvm_hash(tbl) & (lvm_nslots - 1);
		if (lvm_sfree != 0) {
			t = &lvm_tbls[lvm_sfree - 1];
			lvm_sfree = t->fnext;
			os_atomic_inc(&lvm_hseq, relaxed);      /* a reader may stand on its old link */
			os_atomic_thread_fence(release);
		} else {
			t = &lvm_tbls[lvm_sused++];
		}
		for (uint32_t k = 0; k < LVM_SLICES; k++) {
			t->slice[k] = slice[k];
		}
		t->live = user;         /* a user slot is live at once: its slices are made one by one */
		t->user = user;
		t->va = va;
		os_atomic_store(&t->next, lvm_head[h], release);
		os_atomic_store(&t->key, (uint64_t)tbl, release);
		os_atomic_store(&lvm_head[h], (uint32_t)(t - lvm_tbls) + 1, release);
		lvm_ntbls++;
	}
	lck_spin_unlock(&lvm_hash_lock);
	return t;
}

/* stripe lock of tbl held: the slot of a user table that is freed, its slices taken away already */
static void
lvm_remove(struct lvm_tbl *t, vm_offset_t tbl)
{
	const uint32_t me = (uint32_t)(t - lvm_tbls) + 1;

	lck_spin_lock(&lvm_hash_lock);
	uint32_t *at = &lvm_head[lvm_hash(tbl) & (lvm_nslots - 1)];
	while (*at != 0 && *at != me) {
		at = &lvm_tbls[*at - 1].next;
	}
	if (*at == me) {
		os_atomic_store(&t->key, 0, release);
		os_atomic_store(at, t->next, release);
		t->live = 0;
		t->user = 0;
		t->fnext = lvm_sfree;
		lvm_sfree = me;
		lvm_ntbls--;
		lvm_sback++;
	}
	lck_spin_unlock(&lvm_hash_lock);
}

''' + s[b:]
sub('os_atomic_load(&lvm_ntbls, relaxed) < lvm_nslots / 2 &&', 'os_atomic_load(&lvm_ntbls, relaxed) < lvm_nslots &&')
# a slot found without the lock may be somebody else's by the time the lock is there
sub('''	boolean_t s = lvm_lock(l);
	if (t == NULL) {
		t = lvm_find(tbl);
	}
	if (t != NULL && t->live) {
''', '''	boolean_t s = lvm_lock(l);
	if (t == NULL || t->key != (uint64_t)tbl) {
		t = lvm_find(tbl);
	}
	if (t != NULL && t->live) {
''')
sub('''		boolean_t s = lvm_lock(l);
		for (uint32_t k = 0; k < LVM_SLICES; k++) {
			if (t->slice[k] == 0) {
				if (n == 0) {''', '''		boolean_t s = lvm_lock(l);
		ok = t->key == (uint64_t)tbl;
		for (uint32_t k = 0; ok && k < LVM_SLICES; k++) {
			if (t->slice[k] == 0) {
				if (n == 0) {''')
sub('''	if (t == NULL) {
		t = lvm_find(tbl);
	}
	if (t == NULL) {
		uint32_t z[LVM_SLICES] = { 0 };''', '''	if (t == NULL || t->key != (uint64_t)tbl) {
		t = lvm_find(tbl);
	}
	if (spa == 0 && (t == NULL || t->slice[k] == 0)) {
		lvm_unlock(l, s);
		ret = -3;               /* (mk_mixslots.py) gone meanwhile: start again, with a table in hand */
		goto out;
	}
	if (t == NULL) {
		uint32_t z[LVM_SLICES] = { 0 };''')
sub('''	boolean_t s = lvm_lock(l);
	for (uint32_t k = 0; k < LVM_SLICES; k++) {
		if (t->slice[k] != 0) {
			pa[n++] = (pmap_paddr_t)t->slice[k] << 12;
			t->slice[k] = 0;
		}
	}
	lvm_unlock(l, s);
	if (n == 0) {''', '''	boolean_t s = lvm_lock(l);
	if (t->key != (uint64_t)tbl || !t->user) {
		lvm_unlock(l, s);
		return;
	}
	for (uint32_t k = 0; k < LVM_SLICES; k++) {
		if (t->slice[k] != 0) {
			pa[n++] = (pmap_paddr_t)t->slice[k] << 12;
			t->slice[k] = 0;
		}
	}
	lvm_remove(t, tbl);             /* (mk_mixslots.py) */
	lvm_unlock(l, s);
	if (n == 0) {''')
# the trim and the check walk all slots
sub('''		if (os_atomic_load(&t->key, relaxed) == 0 || !t->user) {
			continue;
		}
		lck_spin_t *l = lvm_stripe_of((vm_offset_t)t->key);
		lck_spin_lock(l);
		for (uint32_t k = 0; k < LVM_SLICES && n < lvm_trim_cap; k++) {''', '''		const uint64_t key = os_atomic_load(&t->key, acquire);
		if (key == 0 || !t->user) {
			continue;
		}
		lck_spin_t *l = lvm_stripe_of((vm_offset_t)key);
		lck_spin_lock(l);
		for (uint32_t k = 0; t->key == key && t->user && k < LVM_SLICES && n < lvm_trim_cap; k++) {''')
sub('''		for (uint32_t k = 0; k < LVM_SLICES; k++) {
			if (t->slice[k] == 0) {
				continue;
			}
			(*slices)++;''', '''		for (uint32_t k = 0; k < LVM_SLICES; k++) {
			if (t->key != key || t->slice[k] == 0) {
				continue;
			}
			(*slices)++;''')
sub('''	lvm_tbls = zalloc_permanent(sizeof(struct lvm_tbl) * lvm_nslots, ZALIGN(struct lvm_tbl));
''', '''	lvm_tbls = zalloc_permanent(sizeof(struct lvm_tbl) * lvm_nslots, ZALIGN(struct lvm_tbl));
	lvm_head = zalloc_permanent(sizeof(uint32_t) * lvm_nslots, ZALIGN(uint32_t));
''')
sub('''	printf("LVMIX trim: %llu trims,''', '''	printf("LVMIX slots: %u of %u taken, %u ever, %llu given back\\n", lvm_ntbls, lvm_nslots, lvm_sused, lvm_sback);
	printf("LVMIX trim: %llu trims,''')
open(p, 'w', newline='\n').write(s)
print('mk_mixslots: ok')
