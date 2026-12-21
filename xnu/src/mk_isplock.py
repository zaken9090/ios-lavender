"""lavender: the ISP's tick follows the sensor's frames (patch 1569).

The tick that hands a picture to iOS ran on its own timer, one period after the previous one, and took the VFE's latest frame.
The sensor's clock is not the timer's: now and then a tick found the same frame as the one before (iOS showed it twice) and the
next one a frame later than due (one skipped). The user saw it as jerks in Photo and Square and a shake in Slo-mo at a normal
frame rate. Now, when the VFE gives the frames, the next tick is set a little after the next frame is due (the last one's time +
a period + lv_isp_lock_us, 2000), at once when a frame is waiting, and on the timer as before when the sensor is late (long
exposure). The tick's line counts the frames taken twice and the ones skipped.
lv_isp_lock=0: the timer alone.

usage: python mk_isplock.py XNU_TREE
"""
import sys

T = sys.argv[1]


def edit(p, pairs):
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit(T + '/bsd/dev/sweet_cam.c', [
    ('static volatile uint32_t vf_latest = ~0u, vf_hold = ~0u, vf_seq;\n',
     'static volatile uint32_t vf_latest = ~0u, vf_hold = ~0u, vf_seq;\n'
     'static volatile uint64_t vf_when;      /* lavender (mk_isplock.py) when the latest frame was complete */\n'),
    ('''		vf_latest = vf_cur;
		OSMemoryBarrier();
		vf_seq++;
''', '''		vf_latest = vf_cur;
		vf_when = mach_absolute_time();         /* (mk_isplock.py) */
		OSMemoryBarrier();
		vf_seq++;
'''),
    ('''lv_cam_vfe_frame(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *seq)
{''', '''lv_cam_vfe_when(uint32_t *seq)              /* lavender (mk_isplock.py) */
{
	if (!vf_on || vf_gen != vf_want_gen) {
		return 0;
	}
	*seq = vf_seq;
	return vf_when;
}

int
lv_cam_vfe_frame(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *seq)
{'''),
])
s = open(T + '/bsd/dev/sweet_cam.c', newline='').read()
i = s.index('lv_cam_vfe_when(uint32_t *seq)')
j = s.rindex('\n', 0, i - 1)
assert s[j + 1:i] == 'int\n', repr(s[j - 20:i])
s = s[:j + 1] + 'uint64_t\n' + s[i:]
open(T + '/bsd/dev/sweet_cam.c', 'w', newline='\n').write(s)

edit(T + '/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('static uint32_t s_isp_master;', '''extern "C" uint64_t lv_cam_vfe_when(uint32_t *seq);    /* lavender (mk_isplock.py) */
static uint32_t s_vfe_lastseq, s_vfe_dup, s_vfe_skip;
static uint32_t s_isp_master;'''),
    ('''	next = (next != 0 && next + 2 * period > now && next < now + period) ? next + period : now;
	if (next <= now) {
		next = now + 1;
	}
	thread_call_enter_delayed(s_isp_tc, next);''', '''	next = (next != 0 && next + 2 * period > now && next < now + period) ? next + period : now;
	if (next <= now) {
		next = now + 1;
	}
	/* lavender (mk_isplock.py): after the sensor's next frame rather than on the timer */
	static uint32_t lock = 1, lock_us = 2000, parsed;
	if (!parsed) {
		parsed = 1;
		(void)PE_parse_boot_argn("lv_isp_lock", &lock, sizeof(lock));
		(void)PE_parse_boot_argn("lv_isp_lock_us", &lock_us, sizeof(lock_us));
	}
	uint32_t sq = 0;
	const uint64_t w = lock ? lv_cam_vfe_when(&sq) : 0;
	if (w != 0 && w <= now && now - w < 3 * period) {
		uint64_t m = 0, t;
		nanoseconds_to_absolutetime((uint64_t)lock_us * 1000, &m);
		t = sq != s_vfe_lastseq ? now + 1 : w + period + m;    /* a frame waiting: at once */
		if (t > now) {
			next = t;
		}
	}
	thread_call_enter_delayed(s_isp_tc, next);'''),
    ('''	if (lv_cam_vfe_frame(&pa, &fw, &fh, &seq) != 0 || fw != sw || fh != sh + spare) {
		s_vfe_neon++;
		return false;
	}
''', '''	if (lv_cam_vfe_frame(&pa, &fw, &fh, &seq) != 0 || fw != sw || fh != sh + spare) {
		s_vfe_neon++;
		return false;
	}
	if (seq == s_vfe_lastseq) {                     /* lavender (mk_isplock.py) */
		s_vfe_dup++;
	} else if (seq - s_vfe_lastseq < 16) {
		s_vfe_skip += seq - s_vfe_lastseq - 1;
	}
	s_vfe_lastseq = seq;
'''),
    ('''				LOG("t=%u tick (300 frames): main %llu, second %llu, duo %llu us a frame, %llu.%llu frames a second", isp_ms(),
				    us[0], us[1], us[2], 300000000000ull / (us[3] ? us[3] : 1), 3000000000000ull / (us[3] ? us[3] : 1) % 10);''',
     '''				LOG("t=%u tick (300 frames): main %llu, second %llu, duo %llu us a frame, %llu.%llu frames a second; "
				    "sensor frames taken twice %u, skipped %u", isp_ms(), us[0], us[1], us[2], 300000000000ull / (us[3] ? us[3] : 1),
				    3000000000000ull / (us[3] ? us[3] : 1) % 10, s_vfe_dup, s_vfe_skip);
				s_vfe_dup = s_vfe_skip = 0;'''),
])
print('mk_isplock: ok')
