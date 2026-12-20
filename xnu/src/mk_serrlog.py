"""lavender: a bus error that was recorded (lv_serror=1) is told in the log when it happens.

The record of patch 1047 was printed around the modem's start only; later ones stayed unseen until they were fatal."""
import sys
p = sys.argv[1] + '/iokit/Kernel/arm/LavenderMetrics.cpp'
s = open(p, newline='').read()
a = '''		lv_stall_beat_now();                    /* lavender (mk_stall.py): the stall watchdog's heartbeat */
'''
assert s.count(a) == 1
s = s.replace(a, a + '''		{
			/* lavender (mk_serrlog.py) */
			static uint32_t told;
			const uint32_t have = lv_serror_count;
			if (have != told) {
				IOLog("LVSERR: %u bus errors (%u new): first esr %#llx pc %#llx lr %#llx cpu %llu, last pc %#llx (slide %#llx)\\n", have,
				    have - told, lv_serror_info[0], lv_serror_info[2], lv_serror_info[3], lv_serror_info[4], lv_serror_info[6],
				    (uint64_t)vm_kernel_slide);
				told = have;
			}
		}
''')
b = '#include <pexpert/pexpert.h>\n'
assert s.count(b) == 1
s = s.replace(b, b + '''#include <mach/vm_param.h>
extern "C" volatile uint32_t lv_serror_count;   /* osfmk/arm64/sleh.c (mk_serror.py) */
extern "C" volatile uint64_t lv_serror_info[7];
''')
open(p, 'w', newline='\n').write(s)
print('mk_serrlog: ok')
