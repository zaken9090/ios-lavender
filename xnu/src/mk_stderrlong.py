"""lavender: sweetstderr prints long writes whole, in 480-byte pieces (patch 1299, diagnostics).

mediaserverd's uncaught NSException (YouTube in Safari, 2026-12-07) is one write of the reason and the whole
"First throw call stack"; the tap kept only its first 480 bytes, so the stack was cut after three frames. Now the
rest of a write follows in lines "|NAME|+ ..." of up to 480 bytes each, at most 4 KB of a write.

usage: python mk_stderrlong.py XNU_TREE   (after mk_stderr.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


G = f'{tree}/bsd/kern/sys_generic.c'
patch(G, '''	printf("|%s| %s\\n", p->p_comm, line);
	return 1;
}''', '''	printf("|%s| %s\\n", p->p_comm, line);
	/* lavender (mk_stderrlong.py): the rest of a long write, in pieces of 480 bytes, up to 4 KB */
	for (user_size_t off = sizeof(line) - 1; off < len && off < 4096; ) {
		char more[481];
		size_t m = len - off < sizeof(more) - 1 ? (size_t)(len - off) : sizeof(more) - 1;
		if (copyin(buf + off, more, m) != 0) {
			break;
		}
		more[m] = 0;
		for (size_t i = 0; i < m; i++) {
			if ((unsigned char)more[i] < 0x20) {
				more[i] = ' ';
			}
		}
		printf("|%s|+ %s\\n", p->p_comm, more);
		off += m;
	}
	return 1;
}''')
print('ok')
