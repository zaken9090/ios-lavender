"""lavender: the GPU hang dump also behind the SMMU (patch 1221, diagnostic; boot-arg gpu_hangdump=0: none).

hang_words() printed the IB words only with gpu_identity=1 (GPU address = physical). Since the SMMU is the
default (1197), a hang showed the ring and registers but not the commands. Now each 4 KB page of the range
is looked up in our GPU page tables (l3_for, no table made) and read through a mapping of that page. IB1 is printed
from its base register on (gpu_hangdump_words, 1024) and the 512 words before it.
Seen with glgmem=1 (runs gmb, gnb, gnl): SMMU translation faults at FAR 0x0 / 0x40 in GMEM mode.

usage: python mk_hangdumpsmmu.py XNU_TREE   (after mk_smmuarena.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''/* n dwords at GPU address va (identity SMMU only), 8 a line */
static void
hang_words(const char *why, const char *what, uint64_t va, uint32_t n)
{
	if (!gpu_identity || va == 0 || (va & 3) || n == 0) {
		return;
	}''', '''static uint64_t *l3_for(uint64_t va, bool create);

/* lavender (mk_hangdumpsmmu.py): n dwords at GPU address va behind the SMMU, a page at a time, 8 a line */
static void
hang_words_smmu(const char *why, const char *what, uint64_t va, uint32_t n)
{
	uint32_t done = 0;

	while (done < n) {
		uint64_t at = va + 4ull * done;
		uint64_t *t = l3_for(at, false);
		uint64_t pte = t != NULL ? t[(at >> 12) & 511] : 0;
		if ((pte & 1) == 0) {
			IOLog("TopazGPU: %s: %s+%03x: GPU address %#llx not mapped\\n", why, what, done, at);
			return;
		}
		vm_offset_t m = ml_io_map((vm_offset_t)(pte & 0xffffffff000ull), 0x1000);
		if (m == 0) {
			return;
		}
		volatile uint32_t *w = (volatile uint32_t *)(m + (at & 0xfff));
		uint32_t here = (uint32_t)((0x1000 - (at & 0xfff)) / 4);
		here = here < n - done ? here : n - done;
		for (uint32_t i = 0; i < here; i += 8) {
			IOLog("TopazGPU: %s: %s+%03x: %08x %08x %08x %08x %08x %08x %08x %08x\\n", why, what, done + i, w[i], w[i + 1],
			    w[i + 2], w[i + 3], w[i + 4], w[i + 5], w[i + 6], w[i + 7]);
		}
		done += here;
	}
}

/* n dwords at GPU address va (identity SMMU; behind it: hang_words_smmu), 8 a line */
static void
hang_words(const char *why, const char *what, uint64_t va, uint32_t n)
{
	if (!gpu_identity && va != 0 && (va & 3) == 0 && n != 0) {
		hang_words_smmu(why, what, va, n);
		return;
	}
	if (!gpu_identity || va == 0 || (va & 3) || n == 0) {
		return;
	}''')
sub('''	hang_words(why, "IB1", ib1, 352);''', '''	uint32_t words = 1024;
	(void)PE_parse_boot_argn("gpu_hangdump_words", &words, sizeof(words));
	if (!gpu_identity && ib1 >= 0x800) {
		hang_words(why, "IB1-800", ib1 - 0x800, 512);   /* (in case IB1_BASE moves with the fetch) */
	}
	hang_words(why, "IB1", ib1, gpu_identity ? 352 : words);''')
open(p, 'w', newline='\n').write(s)
print('ok')
