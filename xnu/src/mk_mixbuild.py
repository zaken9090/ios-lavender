"""lavender: build flavour TOPAZ_MIXED - the 16 KiB kernel with two CPU clusters (AMP) (patch 1207,
docs/MIXED-GRANULE.md section 6; CI input topaz_mixed=1).

TOPAZ_MIXED=1 in the build environment (like TOPAZ_4K=1) adds -DTOPAZ_MIXED=1 to the SWEET compiler flags.
The kernel stays the 16 KiB one (__ARM_16K_PG__, ARM_LARGE_MEMORY, link address at -2 TiB) and additionally
gets __ARM_AMP__ and MAX_CPU_CLUSTERS 2, so the Edge scheduler runs with a P and an E cluster as on the
4 KiB kernel. TOPAZ_4K and TOPAZ_MIXED together are an #error.

What this changes on the AMP side: everything AMP in our series is gated on __AMP__ (1203 lv_amp_ute, 1205
lv_amp_uip, the ADT cluster-type parsing in ml_parse_cpu_topology), so it is active in both AMP flavours with
no re-gating. The 4 KiB-only pieces (1200 console, ubc_subr, SweetSurface page size, shared-region CS,
commpage alignment, compact VA layout, the Silver clock of 1202 in LavenderMetrics) stay TOPAZ_4K.
One default differs: lv_amp_ute (1203: utility / background threads prefer the E cluster) defaults to 0 on
TOPAZ_MIXED - the E cluster there is a 4 KiB-granule core that may run kernel threads only (1208), so user
threads must not prefer it (boot-arg lv_amp_ute=1 still turns it on).

Without TOPAZ_MIXED in the environment nothing changes (the 16 KiB and the 4 KiB builds compile as before).

usage: python3 mk_mixbuild.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/makedefs/MakeInc.def',
      '''MACHINE_FLAGS_ARM64_SWEET = -DARM64_BOARD_CONFIG_SWEET                -mcpu=cortex-a53 $(if $(filter 1,$(TOPAZ_4K)),-DTOPAZ_4K=1)
''',
      '''MACHINE_FLAGS_ARM64_SWEET = -DARM64_BOARD_CONFIG_SWEET                -mcpu=cortex-a53 $(if $(filter 1,$(TOPAZ_4K)),-DTOPAZ_4K=1) $(if $(filter 1,$(TOPAZ_MIXED)),-DTOPAZ_MIXED=1)
''')

patch(f'{tree}/pexpert/pexpert/arm64/SWEET.h', '''#if !defined(TOPAZ_4K)
#define __ARM_16K_PG__            1
#else
''', '''#if defined(TOPAZ_4K) && defined(TOPAZ_MIXED)
#error "TOPAZ_4K and TOPAZ_MIXED exclude each other"
#endif
#if !defined(TOPAZ_4K)
#define __ARM_16K_PG__            1
#if defined(TOPAZ_MIXED)
/*
 * lavender (mk_mixbuild.py): the 16 KiB kernel with a P and an E cluster (ADT cluster-type). The E cores
 * walk a 4 KiB mirror of the kernel tables (docs/MIXED-GRANULE.md, xnu 1208) and run kernel threads only.
 */
#define __ARM_AMP__               1
#endif
#else
''')

patch(f'{tree}/pexpert/pexpert/arm64/board_config.h', '''#ifdef ARM64_BOARD_CONFIG_SWEET
#include <pexpert/arm64/SWEET.h>

#define MAX_L2_CLINE                   6
#define MAX_CPUS                       8
#if defined(TOPAZ_4K)
''', '''#ifdef ARM64_BOARD_CONFIG_SWEET
#include <pexpert/arm64/SWEET.h>

#define MAX_L2_CLINE                   6
#define MAX_CPUS                       8
#if defined(TOPAZ_4K) || defined(TOPAZ_MIXED)   /* lavender (mk_mixbuild.py): TOPAZ_MIXED is AMP too */
''')

patch(f'{tree}/osfmk/kern/sched_clutch.c', '''		uint32_t v = 1;         /* runs k8e / k8f (Silver 1747 MHz): late frames 1.5 % -> 0.9-1.2 %, frames started late 90 -> 25 */
''', '''#if defined(TOPAZ_MIXED)
		uint32_t v = 0;         /* lavender (mk_mixbuild.py): the E cluster is a 4 KiB-granule core for kernel threads only */
#else
		uint32_t v = 1;         /* runs k8e / k8f (Silver 1747 MHz): late frames 1.5 % -> 0.9-1.2 %, frames started late 90 -> 25 */
#endif
''')
print('ok')
