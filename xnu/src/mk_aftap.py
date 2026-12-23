"""lavender: a tap on the picture always focuses, also right after a camera start (patch 1604).

Patch 1599 answers a focus request that comes in the first frames after a camera start without moving the lens
when the picture is as sharp as it was at the lock. It took every request of those frames (60: two seconds at
30 fps) that way, and a tap on the picture is one: the manual session of 2026-12-23 has a tap 42 frames after a
change of mode answered twice with "AF kept" (new windows, then iOS's "focus now" with its hold flag) - the user
tapped and the lens did not move.

New: the keeping ends with
  - the first climb of a start,
  - a request that carries the hold flag (iOS sets it for a tap),
  - focus windows that change after a focus request of this start (the start's own windows come before its
    request; later ones are a tap or a zoom).
So only the start's own requests can be kept, as 1599's text said.

usage: python mk_aftap.py XNU_TREE   (after mk_shotarm.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(tree + '/iokit/Kernel/arm/LavenderIsp.cpp', [(
    '''static volatile uint32_t s_af_keep_left;
''',
    '''static volatile uint32_t s_af_keep_left;
static volatile uint32_t s_af_asked;    /* (mk_aftap.py) a focus request has come since the camera's start */
''', 1), (
    '''		isp_af_rescan("asked by iOS", mean);    /* (mk_afios.py; mk_aflocal.py: a climb once locked) */
		return;
	}
''',
    '''		s_af_keep_left = 0;                     /* (mk_aftap.py) the start's keeping ends with its first climb */
		isp_af_rescan("asked by iOS", mean);    /* (mk_afios.py; mk_aflocal.py: a climb once locked) */
		return;
	}
''', 1), (
    '''		s_afs.oneshot = 1;
		s_afs.manual = 0;
		if (op == 0x8415 && len >= 0x2c) {
			s_afs.hold = buf[0xd] != 0;
''',
    '''		s_afs.oneshot = 1;
		s_afs.manual = 0;
		s_af_asked = 1;                         /* (mk_aftap.py) */
		if (op == 0x8415 && len >= 0x2c) {
			s_afs.hold = buf[0xd] != 0;
			if (s_afs.hold) {
				s_af_keep_left = 0;             /* (mk_aftap.py) a tap: the lens is to look for the best place */
			}
''', 1), (
    '''			} else {
				s_afs.oneshot = 1;
				s_afs.hold = 0;
			}
		}
		s_afs.winnew = 0;
''',
    '''			} else {
				s_afs.oneshot = 1;
				s_afs.hold = 0;
				if (s_af_asked) {
					s_af_keep_left = 0;     /* (mk_aftap.py) new windows after the start's request: a tap */
				}
			}
		}
		s_afs.winnew = 0;
''', 1), (
    '''		s_af_keep_left = s_af_keep_fr;          /* (mk_afkeep.py) */
''',
    '''		s_af_keep_left = s_af_keep_fr;          /* (mk_afkeep.py) */
		s_af_asked = 0;                         /* (mk_aftap.py) */
''', 1),
])
print('mk_aftap: ok')
