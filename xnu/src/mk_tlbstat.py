"""lavender: CPU TLB refills per thousand cycles in the metrics (patch 1204, diagnostic; boot-arg lv_tlbstat).

PLAN S2: the 4 KiB-granule kernel (all eight cores) draws 7-13 % fewer frames than the 16 KiB one on the same
four Gold cores (runs k4f vs s16 / d98). Suspect: TLB reach - a full-screen surface is ~2800 4 KiB entries
against ~700 16 KiB ones, and backboardd reads such surfaces with the CPU. To measure before changing
anything: every second, on the four Gold cores (CPUs 0-3), PMU event 0x05 L1D_TLB_REFILL and 0x02
L1I_TLB_REFILL against the cycle counter, as refills per thousand cycles:
  LVT d c0 c1 c2 c3 | i c0 c1 c2 c3
The counters are set again every second (an idle core may lose its PMU state); a counter that went back is
not reported (-). lv_tlbstat=0: no line.

usage: python mk_tlbstat.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


lm = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(lm, '''static void
core_measure(void)
{''', '''/* lavender (mk_tlbstat.py): L1D / L1I TLB refills and cycles on each Gold core */
static struct { uint32_t d, i; uint64_t cyc; } tlb_now[LVM_CPUS], tlb_was[LVM_CPUS];

static void
tlb_xcall(__unused void *arg)
{
	int c = lvm_cpu_number();
	uint64_t v;

	if (c < 0 || c >= LVM_CPUS) {
		return;
	}
	__asm__ volatile ("mrs %0, pmcr_el0" : "=r"(v));
	v |= 1u | (1u << 6);
	__asm__ volatile ("msr pmcr_el0, %0" : : "r"(v));
	v = 0;
	__asm__ volatile ("msr pmselr_el0, %0" : : "r"(v));
	__asm__ volatile ("isb");
	v = 0x05;                                       /* L1D_TLB_REFILL */
	__asm__ volatile ("msr pmxevtyper_el0, %0" : : "r"(v));
	v = 1;
	__asm__ volatile ("msr pmselr_el0, %0" : : "r"(v));
	__asm__ volatile ("isb");
	v = 0x02;                                       /* L1I_TLB_REFILL */
	__asm__ volatile ("msr pmxevtyper_el0, %0" : : "r"(v));
	v = (1ull << 31) | 3u;
	__asm__ volatile ("msr pmcntenset_el0, %0" : : "r"(v));
	__asm__ volatile ("isb");
	__asm__ volatile ("mrs %0, pmevcntr0_el0" : "=r"(v));
	tlb_now[c].d = (uint32_t)v;
	__asm__ volatile ("mrs %0, pmevcntr1_el0" : "=r"(v));
	tlb_now[c].i = (uint32_t)v;
	__asm__ volatile ("mrs %0, pmccntr_el0" : "=r"(v));
	tlb_now[c].cyc = v;
}

static void
tlb_line(void)
{
	char line[200];
	int n = snprintf(line, sizeof(line), "LVT d");

	lvm_xcall(TRUE, tlb_xcall, NULL);
	for (int pass = 0; pass < 2; pass++) {
		if (pass == 1) {
			n += snprintf(line + n, sizeof(line) - n, " | i");
		}
		for (int c = 0; c < LVM_CPUS; c++) {
			uint64_t dc = tlb_now[c].cyc - tlb_was[c].cyc;
			uint32_t now = pass ? tlb_now[c].i : tlb_now[c].d, was = pass ? tlb_was[c].i : tlb_was[c].d;
			if (tlb_now[c].cyc <= tlb_was[c].cyc || now < was || dc < 1000000) {
				n += snprintf(line + n, sizeof(line) - n, " -");
			} else {
				uint64_t per = (uint64_t)(now - was) * 1000000 / dc;     /* per thousand cycles x 1000 */
				n += snprintf(line + n, sizeof(line) - n, " %llu.%03llu", per / 1000, per % 1000);
			}
		}
	}
	for (int c = 0; c < LVM_CPUS; c++) {
		tlb_was[c] = tlb_now[c];
	}
	IOLog("%s\\n", line);
}

static void
core_measure(void)
{''')
patch(lm, '''		if (khz_every != 0 && !quiet && lines % khz_every == 0) {
			core_measure();''', '''		{
			static uint32_t tlbstat = 2;
			if (tlbstat == 2) {
				tlbstat = 1;
				(void)PE_parse_boot_argn("lv_tlbstat", &tlbstat, sizeof(tlbstat));
			}
			if (tlbstat && !quiet) {
				tlb_line();             /* (mk_tlbstat.py) */
			}
		}
		if (khz_every != 0 && !quiet && lines % khz_every == 0) {
			core_measure();''')
print('ok')
