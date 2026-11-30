"""lavender: mixed granule phase C - the Silver (A53) cores as the 4 KiB E cluster of the 16 KiB kernel
(patch 1210, docs/MIXED-GRANULE.md 7; TOPAZ_MIXED build = 1207, phase B = 1208).

The A53 has no 16 KiB granule (ID_AA64MMFR0_EL1.TGran16 = 0): a Silver core can only run on the 4 KiB
kernel mirror. Here:
  - pmap_shadow_cpu_prepare: with lv_mix=2 every CPU of an E cluster (ADT cluster-type 'E') starts on the
    mirror, whether or not lv_mix_4k_cpus names it (lv_mix_e4k=0: only the mask, as in phase B). An E CPU
    that cannot get the mirror (lv_mix < 2, or the mirror not ready in 10 s) is logged loudly: with
    TCR.TG1 = 16 KiB an A53 cannot walk the kernel tables.
  - lv_mix_kpref default 0: with the Silver cores as E, kpref=1 (kernel-map DF/UT/BG threads prefer E)
    cost the home screen 6 fps (run mc1 37.5 fps, mc2 with 0: 43.6, as the 16K default);
  - LVM line ends with " | silver a b c d" (load of CPUs 4-7) when there are more than 4 CPUs;
  - xnu 1202's Silver clock (1747.2 MHz, lv_silver_l) in the TOPAZ_MIXED build too, set only when the
    Silver cores are in use (more than 4 CPUs: cpus=8 with an ADT that lists them, tools/mkadt.py --all8);
    with cpus=4 ABL's Silver boot core is off (shim PSCI CPU_OFF) and the Silver PLL is left alone.

Boot (phase C): ADT shim/out/lavender-full-bt-8c.adt (Gold = P cluster 0, Silver = E cluster 1), boot-args
cpus=8 lv_mix=2 lv_mix_verify=10 (lv_mix_4k_cpus not needed).

usage: python mk_mixsilver.py XNU_TREE   (after mk_mixcore.py and mk_gpuwinval.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


p = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(p, '''	uint64_t bit = 1ULL << cpu;

	if (lvm_mode >= 2 && (lvm_4k_req & bit) != 0) {''', '''	uint64_t bit = 1ULL << cpu;

	/*
	 * lavender (mk_mixsilver.py): an E-cluster CPU (the Silver A53s: no 16 KiB granule) always starts on the
	 * mirror with lv_mix=2; lv_mix_e4k=0 leaves it to lv_mix_4k_cpus (phase B).
	 */
	static uint32_t lvm_e4k = 99;
	if (lvm_e4k == 99) {
		lvm_e4k = 1;
		(void)PE_parse_boot_argn("lv_mix_e4k", &lvm_e4k, sizeof(lvm_e4k));
	}
	cpu_data_t *cdp = (cpu < MAX_CPUS && CpuDataEntries[cpu].cpu_data_vaddr != NULL) ?
	    CpuDataEntries[cpu].cpu_data_vaddr : NULL;
	bool is_e = cdp != NULL && cdp->cpu_cluster_type == CLUSTER_TYPE_E;
	if (is_e && lvm_e4k != 0 && lvm_mode >= 2 && cpu != 0) {
		lvm_4k_req |= bit;
	}
	if (is_e && lvm_mode < 2) {
		printf("LVMIX cpu%d is an E core but lv_mix is %u: it starts in 16 KiB mode (an A53 cannot)\\n", cpu, lvm_mode);
	}

	if (lvm_mode >= 2 && (lvm_4k_req & bit) != 0) {''')

m = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(m, '#if defined(TOPAZ_4K)\n', '#if defined(TOPAZ_4K) || defined(TOPAZ_MIXED)   /* lavender (mk_mixsilver.py) */\n', 2)
patch(m, '''		uint32_t silver_l = 91;                 /* 1747.2 MHz: inside the 872 mV S1 has (mk_silverclock.py) */
		(void)PE_parse_boot_argn("lv_silver_l", &silver_l, sizeof(silver_l));
''', '''		uint32_t silver_l = 91;                 /* 1747.2 MHz: inside the 872 mV S1 has (mk_silverclock.py) */
		(void)PE_parse_boot_argn("lv_silver_l", &silver_l, sizeof(silver_l));
#if defined(TOPAZ_MIXED)
		if (ml_get_cpu_count() <= 4) {
			silver_l = 0;                   /* Silver not in use (cpus=4): its cluster is off, the PLL left alone */
		}
#endif
''')
print('ok')
