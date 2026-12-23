"""lavender: a packed camera surface names its 8-bit picture when that picture is written (patch 1601).

A packed 10-bit camera surface is shown as the 8-bit ring picture the scaler makes for it (mk_m2sp420.py,
mk_twinvalue.py): the surface's showID. The scaler set showID when it picked the ring picture, before it wrote
it. iOS uses the packed surfaces again and again; a swap that still carried the surface from its last use (the
interface redrawn over the same camera picture) then found the new ring picture half written - half of the new
frame over the old one, counted as "swapped while written" (2 in a 15 minute manual session).

New: showID is set when the picture has been written; until then the surface stands for the picture of its last
use, which the ring keeps while the display has it.

usage: python mk_showdone.py XNU_TREE   (after mk_vfring.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(tree + '/iokit/Kernel/arm/LavenderM2Scaler.cpp', [(
    '''	sweet_surface_709(t);                   /* (mk_m2slazy.py) */
	p->showID = t->id;
	return t;
}
''',
    '''	sweet_surface_709(t);                   /* (mk_m2slazy.py) */
	if (p->showID == 0) {
		p->showID = t->id;              /* (mk_showdone.py) its first: nothing older to stand for it */
	}
	return t;
}
''', 1), (
    '''		if (pk != NULL && s_ring_busy == d.s) {
			s_ring_busy = NULL;             /* (mk_ringwait.py) written */
		}
''',
    '''		if (pk != NULL) {
			pk->showID = d.s->id;           /* (mk_showdone.py) written: now the packed surface is shown as it */
		}
		if (pk != NULL && s_ring_busy == d.s) {
			s_ring_busy = NULL;             /* (mk_ringwait.py) written */
		}
''', 1),
])
print('mk_showdone: ok')
