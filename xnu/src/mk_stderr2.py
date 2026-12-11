"""lavender: sweetstderr=NAME[,NAME...] (patch 1387).

The stderr tap (1058) took one name prefix; a comma list lets one boot show two programs (for example
SpringBoard and mediaserverd). Each entry is still a prefix of the process name.

usage: python mk_stderr2.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/kern/sys_generic.c'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static char sweet_stderr_name[32];''', '''static char sweet_stderr_name[64];''')
sub('''	return sweet_stderr_on > 0 && strncmp(p->p_comm, sweet_stderr_name, strlen(sweet_stderr_name)) == 0;''',
    '''	if (sweet_stderr_on <= 0) {
		return 0;
	}
	/* lavender (mk_stderr2.py): a comma list of name prefixes */
	for (const char *w = sweet_stderr_name; *w != 0;) {
		size_t n = 0;
		while (w[n] != 0 && w[n] != ',') {
			n++;
		}
		if (n != 0 && strncmp(p->p_comm, w, n) == 0) {
			return 1;
		}
		w += n;
		if (*w == ',') {
			w++;
		}
	}
	return 0;''')
open(path, 'w', newline='\n').write(s)
print('mk_stderr2: ok')
