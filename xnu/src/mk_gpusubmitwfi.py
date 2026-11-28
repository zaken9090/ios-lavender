"""lavender: each submission waits for the one before to be idle, and ends its render mode (patch 1185).

The rare GPU hangs stop the CP at the CP_WAIT_FOR_IDLE that Mesa's fd5_cache_flush() puts right after
the UCHE invalidate at the start of every command buffer (fd5_emit_restore: SET_RENDER_MODE, the
invalidate, WFI): the UCHE never finishes the invalidate (pg3, da1, ea3, pg6, cj1: IB1 rem 231).
Our ring gave the IBs back to back with only a CACHE_FLUSH_TS event between submissions, so the next
command buffer's invalidate can start while the previous submission's cache flush is still under way.
Linux's a5xx_submit() also ends each submission with CP_SET_RENDER_MODE all zero ("to indicate to the CP
that the IBs are done rendering") before the CACHE_FLUSH_TS; ours did not.
Now (boot-args, both default on):
  lv_gpu_sub_wfi=1    CP_WAIT_FOR_IDLE before a submission's first IB
  lv_gpu_sub_rmode=1  CP_SET_RENDER_MODE 0,0,0,0,0 after its last IB, as Linux

usage: python mk_gpusubmitwfi.py XNU_TREE   (after mk_gpuwatchdog.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


adr = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
patch(adr, '''#define CACHE_FLUSH_TS      4
''', '''#define CACHE_FLUSH_TS      4
#define CP_WAIT_FOR_IDLE    0x26                /* lavender (mk_gpusubmitwfi.py) */
#define CP_SET_RENDER_MODE  0x6c
''')
src = open(adr, newline='').read()
i = src.find('/* IBs then CACHE_FLUSH_TS writing the submission')
j = src.find('\tfor (uint32_t i = 0; i < count; i++) {\n\t\temit(pkt7(CP_INDIRECT_BUFFER, 3));', i)
assert i > 0 and j > i, (i, j)
block = src[i:j + 200]
assert block.count('uint32_t need = 4 * count + 5;') == 1, block[:400]
patch(adr, '''	uint32_t need = 4 * count + 5;
''', '''	uint32_t need = 4 * count + 5 + 1 + 6;      /* lavender: + WFI, + SET_RENDER_MODE (mk_gpusubmitwfi.py) */
	static int sub_wfi = -1, sub_rmode = -1;
	if (sub_wfi < 0) {
		uint32_t v = 1;
		PE_parse_boot_argn("lv_gpu_sub_wfi", &v, sizeof(v));
		sub_wfi = v != 0;
		v = 1;
		PE_parse_boot_argn("lv_gpu_sub_rmode", &v, sizeof(v));
		sub_rmode = v != 0;
	}
''')
patch(adr, '''	for (uint32_t i = 0; i < count; i++) {
		emit(pkt7(CP_INDIRECT_BUFFER, 3));
		emit((uint32_t)addresses[i]);
		emit((uint32_t)(addresses[i] >> 32));
		emit(words[i]);
	}
''', '''	if (sub_wfi) {
		emit(pkt7(CP_WAIT_FOR_IDLE, 0));        /* lavender: the submission before is idle first */
	}
	for (uint32_t i = 0; i < count; i++) {
		emit(pkt7(CP_INDIRECT_BUFFER, 3));
		emit((uint32_t)addresses[i]);
		emit((uint32_t)(addresses[i] >> 32));
		emit(words[i]);
	}
	if (sub_rmode) {
		emit(pkt7(CP_SET_RENDER_MODE, 5));      /* lavender: "the IBs are done rendering" (Linux a5xx_submit) */
		for (int k = 0; k < 5; k++) {
			emit(0);
		}
	}
''')
print('ok')
