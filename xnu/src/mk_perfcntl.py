r"""lavender: the A512's performance counters on after the GPU's init (patch 1218).

TopazAdreno's init wrote 1 to 0x500, commented RBBM_PERFCTR_CNTL; on a5xx that register is 0x464 (Linux
a5xx_hw_init: RBBM_PERFCTR_CNTL = 1, then CP_PERFCTR_CP_SEL_0 = PERF_CP_ALWAYS_COUNT). Only TopazRpm's early power
probe wrote 0x464, and the GPU's reset clears it, so CP counter 0 stood still: Mesa's timer queries (CP_EVENT_WRITE
RB_DONE_TS + TIMESTAMP, fd5_query.c) all came to 0 ns (run gt6, userland patch_gputime). Now 0x464 = 1 as well
(0x500 is left as it was).

usage: python mk_perfcntl.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
s = open(p, newline='').read()
old = '''	gpu_wr(0x500, 1);                               /* RBBM_PERFCTR_CNTL */
'''
new = '''	gpu_wr(0x500, 1);                               /* (was taken for RBBM_PERFCTR_CNTL) */
	gpu_wr(0x464, 1);                               /* RBBM_PERFCTR_CNTL: counters on (mk_perfcntl.py: timer queries) */
'''
assert s.count(old) == 1
s = s.replace(old, new)
open(p, 'w', newline='\n').write(s)
print('ok')
