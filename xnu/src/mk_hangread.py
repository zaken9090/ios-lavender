#!/usr/bin/env python3
"""lavender 1556: the GPU's hang report reads memory without mapping it.

hang_words() (mk_hangdump.py, mk_hangdumpsmmu.py) looked at the command buffers of a stuck GPU through ml_io_map(): a
mapping for good. Behind the SMMU those pages are ordinary ones of a program's GPU buffers. When the program gave such a
buffer back later, the kernel found the page still mapped and panicked (pmap_assert_free), long after the hang the
report was about had been cured by the reset. Now the words are read one by one by physical address.
"""
import sys

p = sys.argv[1] + "/iokit/Kernel/arm/TopazAdreno.cpp"
s = open(p).read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''		vm_offset_t m = ml_io_map((vm_offset_t)(pte & 0xffffffff000ull), 0x1000);
		if (m == 0) {
			return;
		}
		volatile uint32_t *w = (volatile uint32_t *)(m + (at & 0xfff));
		uint32_t here = (uint32_t)((0x1000 - (at & 0xfff)) / 4);
		here = here < n - done ? here : n - done;
		for (uint32_t i = 0; i < here; i += 8) {
''', '''		const uint64_t pa = (pte & 0xffffffff000ull) + (at & 0xfff);
		uint32_t here = (uint32_t)((0x1000 - (at & 0xfff)) / 4);
		here = here < n - done ? here : n - done;
		for (uint32_t i = 0; i < here; i += 8) {
			uint32_t w[8] = { 0 };
			for (uint32_t k = 0; k < 8 && i + k < here; k++) {
				w[k] = ml_phys_read_word_64(pa + 4 * (i + k));  /* (mk_hangread.py) */
			}
''')
sub("why, what, done + i, w[i], w[i + 1],\n			    w[i + 2], w[i + 3], w[i + 4], w[i + 5], w[i + 6], w[i + 7]);",
    "why, what, done + i, w[0], w[1],\n			    w[2], w[3], w[4], w[5], w[6], w[7]);")
sub("static uint64_t *l3_for(uint64_t va, bool create);\n\n/* lavender (mk_hangdumpsmmu.py)",
    "static uint64_t *l3_for(uint64_t va, bool create);\nextern \"C\" unsigned int ml_phys_read_word_64(addr64_t paddr);\n\n/* lavender (mk_hangdumpsmmu.py)")
open(p, "w").write(s)
