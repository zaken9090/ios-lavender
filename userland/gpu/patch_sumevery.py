"""lavender: a surface whose IOSurface seed has not moved is added up once every 30 frames (glsumevery=N, default 30;
1 = every look as before, 0 = never: the seed alone) instead of every frame or 2nd frame (eagl.c surface_changed).

The sums are there for writers that change a surface without moving its seed. Runs sw2 (home bench) and sw3
(app-open script x3) with glsumwho=1 (patch_sumwho.py): not one such change - every change the sums found was a
surface's first look, which still is added up at once. They cost ~150 ms of backboardd a second on the home
screen (pg1, glsumstat) and ~2 fps (glsumoff=1, su1-su4: slow home 43.2 / 45.6 vs 41.9 / 42.8). Every 30th frame
keeps a check for such writers (a change of theirs shows up to half a second late).

usage: python patch_sumevery.py EAGL_C   (after patch_sumwho.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int sum_who;                     /* lavender: boot-arg glsumwho=1 (patch_sumwho.py, diagnostic) */
''', '''static int sum_who;                     /* lavender: boot-arg glsumwho=1 (patch_sumwho.py, diagnostic) */
static unsigned sum_every = 30;         /* lavender: boot-arg glsumevery=N (patch_sumevery.py): frames between sums */
''')
sub('''	if (image->quiet >= 30 && image->looked != 0 && e->frames + 1 - image->looked < 2) {
		return false;
	}''', '''	if (image->quiet >= 30 && image->looked != 0 && e->frames + 1 - image->looked < 2) {
		return false;
	}
	/* lavender (patch_sumevery.py): once looked at, a surface is added up every sum_every frames (0: never) */
	if (image->looked != 0 && (sum_every == 0 || e->frames + 1 - image->looked < sum_every)) {
		return false;
	}''')
sub('''		sum_who = strstr(arguments, "glsumwho=1") != NULL;          /* lavender: patch_sumwho.py */
''', '''		sum_who = strstr(arguments, "glsumwho=1") != NULL;          /* lavender: patch_sumwho.py */
		if ((argument = strstr(arguments, "glsumevery=")) != NULL) {     /* lavender: patch_sumevery.py */
			sum_every = (unsigned)strtoul(argument + 11, NULL, 10);
		}
''')
open(path, 'w', newline='\n').write(s)
print('ok')
