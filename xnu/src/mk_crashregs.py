"""lavender: the crash report prints x0-x28 for SIGSEGV / SIGBUS (patch 1304).

The CRASH lines had pc, lr, sp, fp and far only. For a bad store inside a library (H264SW writing a
decoded frame to an address in the shared cache, run mv2) the registers say where the address came
from. Now a "CRASH name x0" ... line, four registers a line, for signals 10 and 11. DIAG, on with the
crash report (no boot-arg: it costs nothing until a process crashes).

usage: python mk_crashregs.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


E = f'{tree}/osfmk/kern/exception.c'

patch(E, '''	if (sig == 11 || sig == 10) {
		/* Which mapping the faulting address is in, or which two it falls between. */
		uint64_t far = (uint64_t)saved_state64(ss)->far;''', '''	if (sig == 11 || sig == 10) {
		/* lavender (mk_crashregs.py): the general registers, four a line */
		for (int r = 0; r < 29; r += 4) {
			n = snprintf(line, sizeof(line), "CRASH %s x%d", name, r);
			for (int k = r; k < r + 4 && k < 29; k++) {
				n += snprintf(line + n, sizeof(line) - n, " 0x%llx", saved_state64(ss)->x[k]);
			}
			printf("%s\\n", line);
		}
	}
	if (sig == 11 || sig == 10) {
		/* Which mapping the faulting address is in, or which two it falls between. */
		uint64_t far = (uint64_t)saved_state64(ss)->far;''')
print('ok')
