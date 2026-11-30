"""lavender: the mixed build's defaults - Silver in use, seven daemons on it (patch 1215).

User 2026-11-30: "if nothing better comes out of Silver, set Silver with the 7". The TOPAZ_MIXED kernel now starts
with lv_mix=2 (the Silver cores on the 4 KiB mirror), lv_mix_e=1 and lv_mix_tset=0x7F (dasd, biomed, coreduetd,
contextstored, duetexpertd, analyticsd, mobileassetd on Silver through 4 KiB user shadows). Measured
(docs/MIXED-GRANULE.md 14): slow home 44.2 / 41.8 fps (no Silver use: 42.9), app-open long frames 27 / 18 (27 / 41),
verify bad 0. All 25 daemons cost ~10 %; kernel threads on Silver too (kpref=2) gave nothing more.
Boot-args still override: lv_mix=0 (mirror off), lv_mix_e=0 (kernel threads only), lv_mix_tset=0 (all 25).
The plain 16 KiB build (CI topaz_mixed=0) keeps lv_mix=0.

usage: python mk_mixdefault.py XNU_TREE   (after mk_mixuser.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


S = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(S, '''	uint32_t on = 0, v;
''', '''#if defined(TOPAZ_MIXED)
	uint32_t on = 2, v;     /* lavender (mk_mixdefault.py): the mixed build uses the Silver cores by default */
#else
	uint32_t on = 0, v;
#endif
''')
patch(S, '''uint32_t lv_mix_e;                      /* lv_mix_e: 0 kernel threads only (phase C), 1 the processes in lv_mix_tasks */''',
      '''uint32_t lv_mix_e = 1;                  /* lv_mix_e: 0 kernel threads only (phase C), 1 the processes in lv_mix_tasks (mk_mixdefault.py: 1) */''')
patch(S, '''static uint64_t lvm_tset;               /* lv_mix_tset: bit i = the i-th name of lv_mix_tasks (0 = all of them) */''',
      '''static uint64_t lvm_tset = 0x7F;        /* lv_mix_tset: bit i = the i-th name of lv_mix_tasks (0 = all); mk_mixdefault.py: the first 7 */''')
print('ok')
