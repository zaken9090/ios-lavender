"""lavender: lv_ctlr=1 - each core's CPUACTLR_EL1 / CPUECTLR_EL1 in the log (patch 1219, diagnostic).

The kernel's memcpy runs at 1.5-2.5 GB/s on a Gold core and scales with its clock; an A73 at 2.2 GHz should
stream several GB/s. The data prefetchers of Cortex-A73 / A53 are set in these implementation-defined
registers (A73 TRM: CPUACTLR_EL1 S3_1_C15_C2_0, CPUECTLR_EL1 S3_1_C15_C2_1; A53 the same encodings). Read at
EL1 only if EL3/EL2 allow it (ACTLR_ELx): otherwise an undefined-instruction exception - so opt-in.
Line: "LVCTLR cpuN midr M actlr A ectlr E".
lv_ctlr=2 also writes lv_ctlr_ectlr_set / lv_ctlr_ectlr_clr / lv_ctlr_actlr_set / lv_ctlr_actlr_clr bits (hex) on
every core and logs the values read back (experiments: prefetch settings).

usage: python mk_cpuctlr.py XNU_TREE   (after mk_memhog.py)
"""
import sys

tree = sys.argv[1]
NL = chr(92) + 'n'


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


m = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(m, '''static void
cpu_report(void)
{''', '''/* lavender (mk_cpuctlr.py): CPUACTLR_EL1 / CPUECTLR_EL1 of every core (lv_ctlr=1; =2 also writes) */
static struct { uint64_t actlr, ectlr; uint32_t midr; bool seen; } lv_ctlr_v[LVM_CPUS];
static uint64_t lv_ctlr_as, lv_ctlr_ac, lv_ctlr_es, lv_ctlr_ec;
static uint32_t lv_ctlr_mode;

static void
lv_ctlr_xcall(__unused void *arg)
{
	int c = lvm_cpu_number();
	uint64_t a, e, midr;

	if (c < 0 || c >= LVM_CPUS) {
		return;
	}
	__asm__ volatile ("mrs %0, midr_el1" : "=r"(midr));
	__asm__ volatile ("mrs %0, s3_1_c15_c2_0" : "=r"(a));
	__asm__ volatile ("mrs %0, s3_1_c15_c2_1" : "=r"(e));
	if (lv_ctlr_mode >= 2) {
		uint64_t a2 = (a | lv_ctlr_as) & ~lv_ctlr_ac, e2 = (e | lv_ctlr_es) & ~lv_ctlr_ec;
		if (a2 != a) {
			__asm__ volatile ("msr s3_1_c15_c2_0, %0" : : "r"(a2));
		}
		if (e2 != e) {
			__asm__ volatile ("msr s3_1_c15_c2_1, %0" : : "r"(e2));
		}
		__asm__ volatile ("isb");
		__asm__ volatile ("mrs %0, s3_1_c15_c2_0" : "=r"(a));
		__asm__ volatile ("mrs %0, s3_1_c15_c2_1" : "=r"(e));
	}
	lv_ctlr_v[c].actlr = a;
	lv_ctlr_v[c].ectlr = e;
	lv_ctlr_v[c].midr = (uint32_t)midr;
	lv_ctlr_v[c].seen = true;
}

static void
lv_ctlr_report(void)
{
	PE_parse_boot_argn("lv_ctlr", &lv_ctlr_mode, sizeof(lv_ctlr_mode));
	if (lv_ctlr_mode == 0) {
		return;
	}
	PE_parse_boot_argn("lv_ctlr_actlr_set", &lv_ctlr_as, sizeof(lv_ctlr_as));
	PE_parse_boot_argn("lv_ctlr_actlr_clr", &lv_ctlr_ac, sizeof(lv_ctlr_ac));
	PE_parse_boot_argn("lv_ctlr_ectlr_set", &lv_ctlr_es, sizeof(lv_ctlr_es));
	PE_parse_boot_argn("lv_ctlr_ectlr_clr", &lv_ctlr_ec, sizeof(lv_ctlr_ec));
	lvm_xcall(TRUE, lv_ctlr_xcall, NULL);
	for (int c = 0; c < LVM_CPUS; c++) {
		if (lv_ctlr_v[c].seen) {
			IOLog("LVCTLR cpu%d midr %08x actlr %#llx ectlr %#llx%s\\n", c, lv_ctlr_v[c].midr, lv_ctlr_v[c].actlr,
			    lv_ctlr_v[c].ectlr, lv_ctlr_mode >= 2 ? " (after the writes)" : "");
		}
	}
}

static void
cpu_report(void)
{
	lv_ctlr_report();                               /* lavender: mk_cpuctlr.py */''')
print('ok')
