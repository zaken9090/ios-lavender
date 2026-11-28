"""lavender: the profiler's full report per image, to sum samples by function (patch 1180, S5).

The profiler (sweetprof=NAME, xnu 1148/1149) prints, for each of the busiest images, only its 25 busiest
64-byte pieces with 3+ samples. backboardd's time in libOSMesa is flat (pf7: those 25 pieces held 419 of
3353 samples), so its functions cannot be summed from that. With sweetprof_full=1 every piece with any
sample of the 4 busiest named images is printed, as "SPR NAME IMAGE +0xOFF n N" (tools/mesasym.py and
dscsym.py add them up by symbol). Default off: the report as before.

usage: python mk_proffull.py XNU_TREE   (after mk_gpu647.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


exc = f'{tree}/osfmk/kern/exception.c'
patch(exc, '''		qsort(buf, m, sizeof(buf[0]), lvp_cmp);
		for (int t = 0; t < 25; t++) {''', '''		qsort(buf, m, sizeof(buf[0]), lvp_cmp);
		{
			/* lavender (mk_proffull.py): sweetprof_full=1 - every piece of the 4 busiest images */
			static int full = -1;
			if (full < 0) {
				full = 0;
				PE_parse_boot_argn("sweetprof_full", &full, sizeof(full));
			}
			if (full && a < 5) {
				for (uint32_t i = 0; i < m;) {
					uint32_t j = i;
					while (j < m && buf[j] == buf[i]) {
						j++;
					}
					printf("SPR %s %s +0x%llx n %u\\n", name, lvp_img[k].name, buf[i], j - i);
					i = j;
				}
			}
		}
		for (int t = 0; t < 25; t++) {''')
print('ok')
