"""lavender: the profiler walks user stacks (patch 1475).

sweetprof gave each user sample's pc and lr only, too little to tell which code calls a busy library (the Portrait
preview: the Camera app spends a core in CoreGraphics drawing). With sweetprof_ustk=N (1..12) each user sample also
keeps up to N return addresses from the frame-pointer chain, read in the sampling interrupt through AT S1E0R
(the interrupted thread's own translation; a page that is not mapped ends the walk, nothing faults), and the report
adds "u stk" lines: the return addresses found in most samples (each counted once a sample). Off by default.

usage: python mk_profustack.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/osfmk/kern/exception.c'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)


sub('''static uint64_t lvp_lr2[LVP_N];                 /* lavender (mk_profkcaller.py): kernel samples, one frame up */''',
    '''static uint64_t lvp_lr2[LVP_N];                 /* lavender (mk_profkcaller.py): kernel samples, one frame up */
#define LVP_UD 12                               /* lavender (mk_profustack.py): user return addresses a sample */
static uint64_t lvp_ustk[LVP_N][LVP_UD];
static uint32_t lvp_ud;                         /* sweetprof_ustk */
extern pmap_paddr_t vm_first_phys, vm_last_phys;

/* a user word through the interrupted thread's translation; false if not mapped */
static bool
lvp_uread(uint64_t va, uint64_t *out)
{
	uint64_t par;
	__asm__ volatile ("at s1e0r, %1\\n\\tisb\\n\\tmrs %0, par_el1" : "=r"(par) : "r"(va));
	if (par & 1) {
		return false;
	}
	pmap_paddr_t pa = (par & 0x0000fffffffff000ull) | (va & 0xfffull);
	if (pa < vm_first_phys || pa + 8 > vm_last_phys) {     /* managed DRAM only */
		return false;
	}
	*out = *(volatile const uint64_t *)phystokv(pa);
	return true;
}''')
sub('''	lvp_lr2[i] = 0;
	if (!lvp_user[i]) {''', '''	lvp_lr2[i] = 0;
	if (lvp_user[i] && lvp_ud != 0) {      /* (mk_profustack.py) */
		uint64_t fp = get_saved_state_fp(is), next, ret;
		uint32_t d = 0;
		for (; d < lvp_ud && fp != 0 && (fp & 7) == 0 && fp < (1ull << 47); d++) {
			if (!lvp_uread(fp + 8, &ret) || !lvp_uread(fp, &next)) {
				break;
			}
			lvp_ustk[i][d] = ret & 0x0000fffffffffffcull;
			if (next <= fp || next - fp > (1u << 20)) {
				d++;
				break;
			}
			fp = next;
		}
		for (; d < LVP_UD; d++) {
			lvp_ustk[i][d] = 0;
		}
	}
	if (!lvp_user[i]) {''')
sub('''	lvp_top(name, "k lr2", kbuf, nk, 30, NULL);''', '''	lvp_top(name, "k lr2", kbuf, nk, 30, NULL);
	if (lvp_ud != 0) {                      /* (mk_profustack.py) each return address once a sample */
		uint32_t cap = n * LVP_UD, m = 0;
		uint64_t *all = (uint64_t *)kalloc_data(cap * sizeof(uint64_t), Z_WAITOK);
		if (all != NULL) {
			for (uint32_t i = 0; i < n; i++) {
				if (!lvp_user[i]) {
					continue;
				}
				for (uint32_t d = 0; d < LVP_UD && lvp_ustk[i][d] != 0; d++) {
					bool seen = false;
					for (uint32_t e = 0; e < d; e++) {
						seen |= lvp_ustk[i][e] == lvp_ustk[i][d];
					}
					if (!seen) {
						all[m++] = lvp_ustk[i][d];
					}
				}
			}
			lvp_top(name, "u stk", all, m, 60, map);
			kfree_data(all, cap * sizeof(uint64_t));
		}
	}''')
sub('''	lvp_n = lvp_looks = 0;
	lvp_task = task;''', '''	lvp_n = lvp_looks = 0;
	lvp_ud = 0;
	if (PE_parse_boot_argn("sweetprof_ustk", &lvp_ud, sizeof(lvp_ud)) && lvp_ud > LVP_UD) {
		lvp_ud = LVP_UD;
	}
	lvp_task = task;''')
open(p, 'w', newline='\n').write(s)
print('mk_profustack: ok')
