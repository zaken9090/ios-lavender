"""lavender: M2S's P3 conversion and 10-bit packing with NEON (patch 1477).

Every Video-preview frame the M2S driver turns the 8-bit picture into P3 and packs it into the 'p420' surface
(mk_m2sp420.py): 13-16 ms of one Gold core a frame, more than the rotation itself, also without zoom (the line "P3 +
packing ... in N us"; DIAG run zd1217a: the zoomed rows take 15 of the 28 ms, the rest is this). The loops are
integer and wide: 16 luma samples of two rows and 8 chroma pairs at a time, 24 samples packed at a time, the same
bytes as the scalar loops (tests/m2sneon.c, run natively on arm64).

NEON in this kernel is safe: every exception, from the kernel too, saves q0-q31 (exception_asm.h SPILL_REGISTERS),
and a thread switch keeps d8-d15 (cswitch.s); the rest are the caller's by the ABI. The loops are a file of their own
(LavenderNeon.cpp): the kernel's headers have a uint32x4_t that arm_neon.h does not accept, and the kernel is built
with -nostdinc, so this one file gets the compiler's own headers, after the kernel's. Boot-arg lv_m2s_neon=0: the
scalar loops.

usage: python mk_m2sneon.py XNU_TREE
"""
import os
import sys

T = sys.argv[1]
H = os.path.dirname(os.path.abspath(__file__))


def edit(p, pairs):
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:70])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


def copy(name):
    with open(T + '/iokit/Kernel/arm/' + name, 'w', newline='\n') as f:
        f.write(open(H + '/' + name, newline='').read())


copy('LavenderM2Neon.h')
copy('LavenderNeon.cpp')

edit(T + '/iokit/conf/files.arm64', [(
    'iokit/Kernel/arm/LavenderIsp.cpp                                 optional iokitcpp\n',
    'iokit/Kernel/arm/LavenderIsp.cpp                                 optional iokitcpp\n'
    'iokit/Kernel/arm/LavenderNeon.cpp                                optional iokitcpp\n')])
edit(T + '/iokit/conf/Makefile.arm64', [(
    'IOHibernateIO.cpo_INCFLAGS += -I$(SRCROOT)/osfmk\n',
    'IOHibernateIO.cpo_INCFLAGS += -I$(SRCROOT)/osfmk\n'
    '# lavender (mk_m2sneon.py): arm_neon.h, the compiler\'s own headers after the kernel\'s\n'
    'LavenderNeon.cpo_INCFLAGS += -idirafter $(shell $(CC) -print-resource-dir)/include\n')])

edit(T + '/iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''/* one row of 8-bit samples as 10-bit, three a word, low bits first */
''', '''/* lavender (mk_m2sneon.py), LavenderNeon.cpp: each returns the samples done from the row's start */
extern "C" uint32_t lv_neon_row_pack10(uint32_t *dst, const uint8_t *src, uint32_t n, bool full);
extern "C" uint32_t lv_neon_row_p3(uint8_t *y0, uint8_t *y1, uint8_t *c, uint32_t w, int ka, int kb, int lo, int hi);
static uint32_t s_m2s_neon = 1;         /* lv_m2s_neon=0: the scalar loops */

/* one row of 8-bit samples as 10-bit, three a word, low bits first */
'''),
    ('''	uint32_t x = 0;
	if (full) {
		for (; x + 2 < n; x += 3) {''', '''	uint32_t x = 0;
	if (s_m2s_neon) {
		x = lv_neon_row_pack10(dst, src, n, full);
		dst += x / 3;
	}
	if (full) {
		for (; x + 2 < n; x += 3) {'''),
    ('''			for (uint32_t cx = 0; cx < d->w / 2; cx++) {
''', '''			for (uint32_t cx = s_m2s_neon ? lv_neon_row_p3(y0, y1, c, d->w, ka, kb, lo, hi) / 2 : 0; cx < d->w / 2; cx++) {
'''),
    ('''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));
''', '''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));
	PE_parse_boot_argn("lv_m2s_neon", &s_m2s_neon, sizeof(s_m2s_neon));        /* (mk_m2sneon.py) */
'''),
])
print('mk_m2sneon: ok')
