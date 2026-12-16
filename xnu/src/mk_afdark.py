"""lavender: no AF sweep on black frames (patch 1476).

The first AF of a camera start is a whole sweep (23 lens positions over ~2.3 s, the buzz the user hears). It ran on
the sensor's first frames, still black (mean luma 3, steady, so the settled-exposure gate let it through): the
sharpness of a black picture is noise, the lock arbitrary, and climbs had to correct it later (run pt1216e). Now no
AF starts while the mean luma is below lv_af_minluma (default 10); the lens waits where it is.

usage: python mk_afdark.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)


sub('''static uint32_t s_af_local = 1;
''', '''static uint32_t s_af_local = 1;
static uint32_t s_af_minluma = 10;      /* (mk_afdark.py) lv_af_minluma */
''')
sub('''	if (s_afs.phase == 0 && s_afs.still < 6) {
		return;
	}''', '''	if (s_afs.phase == 0 && (s_afs.still < 6 || mean < s_af_minluma)) {    /* (mk_afdark.py) not on black frames */
		return;
	}''')
sub('''	PE_parse_boot_argn("lv_af_local", &s_af_local, sizeof(s_af_local));     /* (mk_aflocal.py) */''',
    '''	PE_parse_boot_argn("lv_af_local", &s_af_local, sizeof(s_af_local));     /* (mk_aflocal.py) */
	PE_parse_boot_argn("lv_af_minluma", &s_af_minluma, sizeof(s_af_minluma));       /* (mk_afdark.py) */''')
open(p, 'w', newline='\n').write(s)
print('mk_afdark: ok')
