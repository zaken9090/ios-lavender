"""lavender: the 4 KiB start table is always built with lv_mix=2 (patch 1333).

The mirror thread built the V=P start table only when some CPU had already asked to start on the mirror
(lvm_4k_req != 0) at the moment the first build ended. A Silver core asks in its own start step
(pmap_shadow_cpu_prepare, mk_mixsilver.py), which normally comes first. Boot ug2 (2026-12-09), the boot after
the USB guard's restart: printing the 63 KB dump of the last boot delayed the start of cpu3, the first build
ended before cpu4 asked ("4K cpus 0x0 ... vp 0x0"), the table was never built and cpu4 waited for the mirror
for good ("still waiting for the mirror, 390 s", no root file system). So every boot that follows a stall or
guard dump could hang. The table (three 4 KiB pages) is now built whenever lv_mix is 2.

usage: python mk_mixvp.py XNU_TREE   (after mk_wmiq.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/osfmk/arm/pmap/pmap_shadow.c'
s = open(path, newline='').read()
old = '''	if (lvm_4k_req != 0) {
		lvm_vp_build();
	}
	printf("LVMIX mix: lv_mix 2,'''
new = '''	lvm_vp_build();                 /* lavender (mk_mixvp.py): always; a CPU may ask after this point */
	printf("LVMIX mix: lv_mix 2,'''
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('mk_mixvp: ok')
