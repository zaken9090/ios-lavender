"""lavender: where a frame's time goes in the ISP's tick (patch 1568).

Portrait gave 18.4 frames a second: the tick fills the back camera's picture, then (two cameras) the telephoto's pictures and the
depth feed, then the second camera's wide view, one after the other. Every 300 frames:
  LV ISP: tick (300 frames): main N, second N, duo N us a frame, N frames a second

usage: python mk_isptick.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''		uint32_t fno = ++s_isp_fno;
		uint64_t now = mach_absolute_time();
''', '''		uint32_t fno = ++s_isp_fno;
		uint64_t now = mach_absolute_time();
		static uint64_t tk_sum[3], tk_t0;       /* lavender (mk_isptick.py) */
		static uint32_t tk_n;
''')
sub('''		if (s_isp_run == 3) {
			isp_second(fno, now, bi.sid);   /* lavender (mk_isptele.py) */
''', '''		const uint64_t tk1 = mach_absolute_time();
		uint64_t tk2 = tk1;
		if (s_isp_run == 3) {
			isp_second(fno, now, bi.sid);   /* lavender (mk_isptele.py) */
			tk2 = mach_absolute_time();
''')
sub('''			OSSafeReleaseNULL(sw);
		}
		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);''', '''			OSSafeReleaseNULL(sw);
		}
		{                                       /* (mk_isptick.py) */
			const uint64_t tk3 = mach_absolute_time();
			tk_sum[0] += tk1 - now;
			tk_sum[1] += tk2 - tk1;
			tk_sum[2] += tk3 - tk2;
			if (tk_n++ == 0) {
				tk_t0 = now;
			} else if (tk_n == 301) {
				uint64_t us[4];
				for (int i = 0; i < 3; i++) {
					absolutetime_to_nanoseconds(tk_sum[i], &us[i]);
					us[i] /= 300000;
				}
				absolutetime_to_nanoseconds(now - tk_t0, &us[3]);
				LOG("t=%u tick (300 frames): main %llu, second %llu, duo %llu us a frame, %llu.%llu frames a second", isp_ms(),
				    us[0], us[1], us[2], 300000000000ull / (us[3] ? us[3] : 1), 3000000000000ull / (us[3] ? us[3] : 1) % 10);
				tk_sum[0] = tk_sum[1] = tk_sum[2] = 0;
				tk_n = 0;
			}
		}
		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);''')
open(p, 'w', newline='\n').write(s)
print('mk_isptick: ok')
