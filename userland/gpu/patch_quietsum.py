"""lavender: how often a quiet surface is added up again (eagl.c, boot-arg glquiet=N, default 2).

surface_changed() adds up a copied IOSurface's memory at every bind to notice writes that do not move
the surface's seed (the refill is asked for only when the seed stayed: eagl.c "seed != ... ||
surface_changed"). Measured with glsumstat=1 (run ss1, home page swipes, userland 46309069722): ~200 ms
of adding up a second, ~20 % of a core of backboardd (the CPU-bound one since patch_memo.py), for 0-4
changes a second (Settings: up to ~30, all in small surfaces). A surface whose sum stayed the same for
30 looks in a row was already added up every 2nd frame only; glquiet=N makes that every Nth frame
(1..16). A write to a quiet surface that leaves the seed alone is then seen up to N frames later.

usage: python patch_quietsum.py EAGL_C   (after patch_sumstat.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static size_t sum_full_below = 1u << 20;''', '''static unsigned quiet_every = 2;        /* lavender: boot-arg glquiet=N (patch_quietsum.py) */
static size_t sum_full_below = 1u << 20;''')
sub('''	if (image->quiet >= 30 && image->looked != 0 && e->frames + 1 - image->looked < 2) {''',
    '''	if (image->quiet >= 30 && image->looked != 0 && e->frames + 1 - image->looked < quiet_every) {   /* (patch_quietsum.py) */''')
sub('''		if ((argument = strstr(arguments, "glsummb=")) != NULL) {        /* lavender: patch_sumfull.py */''',
    '''		if ((argument = strstr(arguments, "glquiet=")) != NULL) {        /* lavender: patch_quietsum.py */
			long n = strtol(argument + 8, NULL, 10);
			if (n >= 1 && n <= 16) {
				quiet_every = (unsigned)n;
			}
		}
		if ((argument = strstr(arguments, "glsummb=")) != NULL) {        /* lavender: patch_sumfull.py */''')
open(path, 'w', newline='').write(s)
print('patch_quietsum.py: ok')
