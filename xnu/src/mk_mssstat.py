"""lavender: modem and ADSP sleep state in each LVM line (patch 1286).

RPM keeps per-master sleep statistics in its message RAM (stock DT qcom,rpm-master-stats@778150, masters APSS, MPSS,
ADSP, CDSP, TZ at 0x1000 steps; version 2: active_cores, numshutdowns, shutdown_req, wakeup_ind, ...). Read from the
host (lv:peek, runs rs1-rs4) they showed the modem sleeping 28-351 times during boot and then staying awake for good
(12 minutes screen off, run rs2), with or without Wi-Fi (rs3) - the idle cost the modem adds. The moment is in the boot,
before the host can look, so the LVM line now ends with " | mss A N adsp A N" (active cores, shutdowns so far) to put
it next to the log events.

usage: python mk_mssstat.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static volatile uint32_t *tm, *pll_gold, *pll_silver, *gold_rcg, *apcs_common;''',
    '''static volatile uint32_t *tm, *pll_gold, *pll_silver, *gold_rcg, *apcs_common;
static volatile uint32_t *rpm_mstats;           /* lavender (mk_mssstat.py): RPM message RAM 0x778000, master stats */''')
sub('''		if (ns != 0 && !quiet) {
			IOLog("%s\\n", line);
		}''',
    '''		if (rpm_mstats != NULL && n > 0 && (size_t)n < sizeof(line)) {
			/* MPSS at 0x779150, ADSP at 0x77a150: active cores, shutdowns (mk_mssstat.py) */
			n += snprintf(line + n, sizeof(line) - n, " | mss %u %u adsp %u %u", rpm_mstats[0x1150 / 4],
			    rpm_mstats[0x1154 / 4], rpm_mstats[0x2150 / 4], rpm_mstats[0x2154 / 4]);
		}
		if (ns != 0 && !quiet) {
			IOLog("%s\\n", line);
		}''')
sub('''	gfx_cc = (volatile uint32_t *)ml_io_map(0x05066000ull, 0x1000);
	if (tm == NULL''',
    '''	gfx_cc = (volatile uint32_t *)ml_io_map(0x05066000ull, 0x1000);
	rpm_mstats = (volatile uint32_t *)ml_io_map(0x00778000ull, 0x6000);
	if (tm == NULL''')
open(path, 'w', newline='\n').write(s)
print('ok')
