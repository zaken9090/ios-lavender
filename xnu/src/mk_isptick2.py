"""lavender: the two-camera steps of the ISP's tick in detail (patch 1570).

The tick line (mk_isptick.py) gets the telephoto's pictures (the image and the second scaler's), the depth feed and the colour
part of the second camera's view, us a frame.

usage: python mk_isptick2.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('static uint32_t s_vfe_lastseq, s_vfe_dup, s_vfe_skip;\n',
    'static uint32_t s_vfe_lastseq, s_vfe_dup, s_vfe_skip;\n'
    'static uint64_t s_tk2[4];              /* lavender (mk_isptick2.py) tele, tele2, depth, duo colour */\n')
sub('''	if (si != NULL) {
		isp_tele_fill(si, sw, fno);
	}
	if (s2 != NULL) {
		isp_tele_fill(s2, sw, fno);
	}
	isp_dep_feed(sw);               /* (mk_ispdepth.py) */
''', '''	const uint64_t q0 = mach_absolute_time();      /* (mk_isptick2.py) */
	if (si != NULL) {
		isp_tele_fill(si, sw, fno);
	}
	const uint64_t q1 = mach_absolute_time();
	if (s2 != NULL) {
		isp_tele_fill(s2, sw, fno);
	}
	const uint64_t q2 = mach_absolute_time();
	isp_dep_feed(sw);               /* (mk_ispdepth.py) */
	const uint64_t q3 = mach_absolute_time();
	s_tk2[0] += q1 - q0;
	s_tk2[1] += q2 - q1;
	s_tk2[2] += q3 - q2;
''')
sub('''	static uint8_t line[2][2048] __attribute__((aligned(64)));
''', '''	static uint8_t line[2][2048] __attribute__((aligned(64)));
	const uint64_t q0 = mach_absolute_time();      /* (mk_isptick2.py) */
''')
sub('''	/* the main camera sees 0.5413 of its 2000x1500 pixels in the second's 1296x972: 1082x812 */
''', '''	s_tk2[3] += mach_absolute_time() - q0;          /* (mk_isptick2.py) */
	/* the main camera sees 0.5413 of its 2000x1500 pixels in the second's 1296x972: 1082x812 */
''')
sub('''				    3000000000000ull / (us[3] ? us[3] : 1) % 10, s_vfe_dup, s_vfe_skip);
''', '''				    3000000000000ull / (us[3] ? us[3] : 1) % 10, s_vfe_dup, s_vfe_skip);
				uint64_t u2[4];                 /* (mk_isptick2.py) */
				for (int i = 0; i < 4; i++) {
					absolutetime_to_nanoseconds(s_tk2[i], &u2[i]);
					u2[i] /= 300000;
					s_tk2[i] = 0;
				}
				LOG("t=%u tick steps: telephoto %llu, its second picture %llu, depth feed %llu, second camera's colour %llu us",
				    isp_ms(), u2[0], u2[1], u2[2], u2[3]);
''')
open(p, 'w', newline='\n').write(s)
print('mk_isptick2: ok')
