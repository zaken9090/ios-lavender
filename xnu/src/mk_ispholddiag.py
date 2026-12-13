r"""lavender DIAG: how many buffers of each pool iOS holds (patch 1429, to be removed).

Video recording stops the frames ~1 s after its start. Per frame the ISP now counts, per pool, the buffers it has
given to iOS in a completion and not yet got back in a sel 6, and logs it every 10th frame of a session's first
1200 and whenever the queue runs out of an image + metadata pair, with the queued count per pool.

usage: python mk_ispholddiag.py XNU_TREE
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
('''static uint32_t s_isp_sess_sends, s_isp_nopair;''', '''static uint32_t s_isp_sess_sends, s_isp_nopair;
static int32_t s_isp_out[8];                    /* lavender DIAG (mk_ispholddiag.py): per pool, with iOS */
static uint32_t s_isp_sess_frames;

static void
isp_hold_log(const char *why)
{
	uint32_t q[8] = { 0 };
	IOLockLock(s_isp_lock);
	for (uint32_t i = 0; i < s_isp_nbuf; i++) {
		q[s_isp_buf[i].pool & 7]++;
	}
	IOLockUnlock(s_isp_lock);
	LOG("t=%u DIAG hold (%s) frame %u: with iOS p0 %d p1 %d p2 %d p3 %d p4 %d | queued p0 %u p1 %u p2 %u p3 %u p4 %u",
	    isp_ms(), why, s_isp_sess_frames, s_isp_out[0], s_isp_out[1], s_isp_out[2], s_isp_out[3], s_isp_out[4],
	    q[0], q[1], q[2], q[3], q[4]);
}'''),
('''		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
''', '''		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
		if (r == kIOReturnSuccess) {            /* DIAG (mk_ispholddiag.py) */
			OSIncrementAtomic(&s_isp_out[bi.pool & 7]);
			OSIncrementAtomic(&s_isp_out[bm.pool & 7]);
			if (two) {
				OSIncrementAtomic(&s_isp_out[b2.pool & 7]);
			}
		}
		if (++s_isp_sess_frames <= 1200 && s_isp_sess_frames % 10 == 0) {
			isp_hold_log("frame");
		}
'''),
('''		IOLockLock(s_isp_lock);
		s_isp_back++;''', '''		if (s_isp_out[b.pool & 7] > 0) {        /* DIAG (mk_ispholddiag.py) */
			OSDecrementAtomic(&s_isp_out[b.pool & 7]);
		}
		IOLockLock(s_isp_lock);
		s_isp_back++;'''),
('''		s_isp_sess_sends = 0;                   /* (mk_ispsesslog.py) */''', '''		s_isp_sess_sends = 0;                   /* (mk_ispsesslog.py) */
		s_isp_sess_frames = 0;                  /* DIAG (mk_ispholddiag.py) */
		bzero(s_isp_out, sizeof(s_isp_out));'''),
('''		LOG("t=%u no image + metadata pair in 30 ticks; %u queued:", isp_ms(), s_isp_nbuf);''',
 '''		LOG("t=%u no image + metadata pair in 30 ticks; %u queued:", isp_ms(), s_isp_nbuf);
		IOLockUnlock(s_isp_lock);
		isp_hold_log("no pair");        /* DIAG (mk_ispholddiag.py) */
		IOLockLock(s_isp_lock);'''),
])
