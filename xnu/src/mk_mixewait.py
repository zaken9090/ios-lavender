"""lavender: an E-cluster CPU (Silver A53) waits for the 4 KiB kernel mirror as long as it takes (patch 1213).

xnu 1208 starts a CPU in 16 KiB mode when the mirror is not ready within 10 s. An A53 has no 16 KiB granule:
it never comes alive and SweetCPU panics ("cpu=4 startup timeout", run st4, 2026-11-30: cpu0 was busy
printing the stall watchdog's dump, the mirror's ready step - bound to cpu0 - came late). E CPUs now keep
waiting (a line every 10 s); P CPUs keep the 10 s limit.

usage: python mk_mixewait.py XNU_TREE   (after mk_mixsilver.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


p = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
patch(p, '''		for (uint32_t i = 0; i < 100 && os_atomic_load(&lvm_ready, acquire) == 0; i++) {
			assert_wait_timeout((event_t)&lvm_ready, THREAD_UNINT, 100, NSEC_PER_MSEC);
			(void)thread_block(THREAD_CONTINUE_NULL);
		}''', '''		for (uint32_t i = 0; (i < 100 || is_e) && os_atomic_load(&lvm_ready, acquire) == 0; i++) {
			if (i != 0 && i % 100 == 0) {
				printf("LVMIX cpu%d (E): still waiting for the mirror, %u s\\n", cpu, i / 10);  /* lavender (mk_mixewait.py) */
			}
			assert_wait_timeout((event_t)&lvm_ready, THREAD_UNINT, 100, NSEC_PER_MSEC);
			(void)thread_block(THREAD_CONTINUE_NULL);
		}''')
print('ok')
