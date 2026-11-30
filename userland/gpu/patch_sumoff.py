"""lavender: glsumoff=1 (diagnostic, default off) - surface_changed() never adds anything up: a surface counts as
changed only when its IOSurface seed moved. Measures what the sums (~150 ms of backboardd a second on the home
screen, run pg1: 0-2 changes found a second) cost in fps; contents written without a seed change stay stale with it.

usage: python patch_sumoff.py EAGL_C   (after patch_gpuwrote.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int sum_stat;                    /* lavender: boot-arg glsumstat=1 (patch_sumstat.py) */
''', '''static int sum_stat;                    /* lavender: boot-arg glsumstat=1 (patch_sumstat.py) */
static int sum_off;                     /* lavender: boot-arg glsumoff=1 (patch_sumoff.py, diagnostic) */
''')
sub('''	if (!sum_stat) {
		return surface_changed_do(e, image);
	}''', '''	if (sum_off) {
		return false;                   /* lavender: patch_sumoff.py - the seed alone decides */
	}
	if (!sum_stat) {
		return surface_changed_do(e, image);
	}''')
sub('''		sum_stat = strstr(arguments, "glsumstat=1") != NULL;        /* lavender: patch_sumstat.py */
''', '''		sum_stat = strstr(arguments, "glsumstat=1") != NULL;        /* lavender: patch_sumstat.py */
		sum_off = strstr(arguments, "glsumoff=1") != NULL;          /* lavender: patch_sumoff.py */
''')
open(path, 'w', newline='\n').write(s)
print('ok')
