"""lavender: the GPU says "done" after its last pixels are in memory.

freedreno ends a pass by sending the colour cache to memory (PC_CCU_FLUSH_COLOR_TS) and does not wait for it. The fence of the
submission (CACHE_FLUSH_TS) is written by another unit and could come first: a photo read right after had zeroes in the chroma of its
last rows (a green line along the edge, in some photos). The ring waits for idle before the fence.

boot-arg: lv_gpu_fwfi=0: the fence at once, as before.

usage: python mk_fencewfi.py XNU_TREE (after mk_surfplanes.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/TopazAdreno.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:90])
    s = s.replace(old, new)


sub('''	uint32_t need = 4 * count + 5;
''', '''	uint32_t need = 4 * count + 6;
	static uint32_t fwfi = 99;              /* lavender (mk_fencewfi.py) */
	if (fwfi == 99) {
		fwfi = 1;
		(void)PE_parse_boot_argn("lv_gpu_fwfi", &fwfi, sizeof(fwfi));
	}
''')
sub('''	uint32_t fence = seqno;
	emit(pkt7(CP_EVENT_WRITE, 4));
''', '''	uint32_t fence = seqno;
	if (fwfi) {
		emit(pkt7(0x26 /* CP_WAIT_FOR_IDLE */, 0));
	}
	emit(pkt7(CP_EVENT_WRITE, 4));
''')
open(p, 'w', newline='\n').write(s)
