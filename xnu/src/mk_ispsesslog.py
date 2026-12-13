r"""lavender: the ISP logs every session's first buffers and, once, a queue it cannot pair (patch 1425).

The buffer log covered only the first three sends of a boot, so a later session (the video mode's) showed nothing
when it got no frames. Now: the first two buffers of each of a session's first three sends, and after 30 ticks
without an image + metadata pair, the queue (surface, size, format, pool of each).

usage: python mk_ispsesslog.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, s.count(old), old[:70])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch('iokit/Kernel/arm/LavenderIsp.cpp', [
('''static uint32_t s_isp_sent;
''', '''static uint32_t s_isp_sent;
static uint32_t s_isp_sess_sends, s_isp_nopair;    /* lavender (mk_ispsesslog.py): per session */
'''),
('''			if (s_isp_sent < 3 && i < 2) {''', '''			if (s_isp_sess_sends < 3 && i < 2) {'''),
('''		IOLockLock(s_isp_lock);
		s_isp_back++;
		if (s_isp_nbuf < ISP_NBUF) {
			s_isp_buf[s_isp_nbuf++] = b;
		}
		IOLockUnlock(s_isp_lock);
	}
}''', '''		IOLockLock(s_isp_lock);
		s_isp_back++;
		if (s_isp_nbuf < ISP_NBUF) {
			s_isp_buf[s_isp_nbuf++] = b;
		}
		IOLockUnlock(s_isp_lock);
	}
	s_isp_sess_sends++;
}'''),
('''	bool go = isp_take_pair(1, 0, &bi, &bm);
	if (go) {''', '''	bool go = isp_take_pair(1, 0, &bi, &bm);
	/* lavender (mk_ispsesslog.py): no pair for 30 ticks: the queue, once a session */
	if (!go && s_isp_frames == 2 && ++s_isp_nopair == 30) {
		IOLockLock(s_isp_lock);
		LOG("t=%u no image + metadata pair in 30 ticks; %u queued:", isp_ms(), s_isp_nbuf);
		for (uint32_t i = 0; i < s_isp_nbuf && i < 12; i++) {
			LOG("  [%u] surface %u fmt %#x pool %u fields %u %u %u", i, s_isp_buf[i].sid, s_isp_buf[i].fmt, s_isp_buf[i].pool,
			    s_isp_buf[i].f14, s_isp_buf[i].f18, s_isp_buf[i].f1c);
		}
		IOLockUnlock(s_isp_lock);
	}
	if (go) {'''),
('''		s_isp_run = 1;
		s_isp_live_ch''', '''		s_isp_run = 1;
		s_isp_sess_sends = 0;                   /* (mk_ispsesslog.py) */
		s_isp_nopair = 0;
		s_isp_live_ch'''),
])
print('ok')
