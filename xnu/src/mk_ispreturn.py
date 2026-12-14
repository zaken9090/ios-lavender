r"""lavender: the ISP gives its queued buffers back on ReturnAllUnusedBuffers (patch 1446).

Every camera stop (a mode change, the camera switch, leaving the app) took 2.2 s more than it should: H10ISP's
H10ISPFrameReceiver::stopReceive marks the receiver as stopping, sends StopCamera, then ReturnAllUnusedBuffers
(firmware command 0x104) and waits, up to 2001 x 1 ms, for the kernel to give back every buffer it still holds
("Did not get all pending frames back from kernel"). Our StopCamera (sel 59) simply forgot the queued buffers, so the
wait always ran out. While stopping, FrameReceiver::FrameDone takes any completion's buffer IDs (arguments 2..) as
returned buffers (tracking -1, released, out of its list).

Now StopCamera keeps the queue; command 0x104 sends each queued buffer back as a completion {0, 0, surface ID} on
its own async reference and empties the queue. Buffers of a stopped session that no 0x104 asked for are dropped
when the next session starts (the old behaviour). Line: "t=N gave back K buffers (ReturnAllUnusedBuffers)".

usage: python mk_ispreturn.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	uint64_t ref[kOSAsyncRef64Count];
	uint32_t nref;
};
#define ISP_NBUF 64''', '''	uint64_t ref[kOSAsyncRef64Count];
	uint32_t nref;
	uint32_t gen;           /* lavender (mk_ispreturn.py): the session generation it was queued in */
};
#define ISP_NBUF 64
static uint32_t s_isp_gen;      /* (mk_ispreturn.py) one more at every StopCamera */''')

sub('''		IOLockLock(s_isp_lock);
		s_isp_back++;
		if (s_isp_nbuf < ISP_NBUF) {
			s_isp_buf[s_isp_nbuf++] = b;
		}''', '''		IOLockLock(s_isp_lock);
		s_isp_back++;
		b.gen = s_isp_gen;                      /* (mk_ispreturn.py) */
		if (s_isp_nbuf < ISP_NBUF) {
			s_isp_buf[s_isp_nbuf++] = b;
		}''')

sub('''	s_isp_run = 0;
	if (s_isp_lock != NULL) {
		IOLockLock(s_isp_lock);
		s_isp_nbuf = 0;
		IOLockUnlock(s_isp_lock);
	}
}
''', '''	s_isp_run = 0;
	if (s_isp_lock != NULL) {
		/* lavender (mk_ispreturn.py): the queued buffers stay for ReturnAllUnusedBuffers (0x104) */
		IOLockLock(s_isp_lock);
		s_isp_gen++;
		IOLockUnlock(s_isp_lock);
	}
}

/* lavender (mk_ispreturn.py): ReturnAllUnusedBuffers - every queued buffer back to H10ISP, one completion each */
static uint32_t
isp_return_all(void)
{
	static struct isp_buf back[ISP_NBUF];
	uint32_t n;
	if (s_isp_lock == NULL) {
		return 0;
	}
	IOLockLock(s_isp_lock);
	n = s_isp_nbuf;
	memcpy(back, s_isp_buf, sizeof(back[0]) * n);
	s_isp_nbuf = 0;
	IOLockUnlock(s_isp_lock);
	for (uint32_t i = 0; i < n; i++) {
		OSAsyncReference64 ref;
		bzero(ref, sizeof(ref));
		memcpy(ref, back[i].ref, sizeof(uint64_t) * (back[i].nref < kOSAsyncRef64Count ? back[i].nref : kOSAsyncRef64Count));
		ref[kIOAsyncCalloutFuncIndex] = (io_user_reference_t)back[i].cb;
		ref[kIOAsyncCalloutRefconIndex] = (io_user_reference_t)back[i].refcon;
		io_user_reference_t a[3] = { 0, 0, back[i].sid };
		(void)isp_send_async(ref, a, 3);
	}
	return n;
}

/* lavender (mk_ispreturn.py): a new session: the buffers of a stopped one that nobody asked back are dropped */
static void
isp_drop_stale(void)
{
	if (s_isp_lock == NULL) {
		return;
	}
	IOLockLock(s_isp_lock);
	uint32_t k = 0;
	for (uint32_t i = 0; i < s_isp_nbuf; i++) {
		if (s_isp_buf[i].gen == s_isp_gen) {
			s_isp_buf[k++] = s_isp_buf[i];
		}
	}
	s_isp_nbuf = k;
	IOLockUnlock(s_isp_lock);
}
''')

sub('''	switch (op) {
	case 0x21c:''', '''	switch (op) {
	case 0x104:
		/* lavender (mk_ispreturn.py): ReturnAllUnusedBuffers, after StopCamera */
		LOG("t=%u gave back %u buffers (ReturnAllUnusedBuffers)", isp_ms(), isp_return_all());
		what = "return all unused buffers";
		break;
	case 0x21c:''')

sub('''		s_isp_seen = 0;                         /* (mk_ispwait.py) */
		s_isp_waited = 0;''', '''		isp_drop_stale();                       /* (mk_ispreturn.py) */
		s_isp_seen = 0;                         /* (mk_ispwait.py) */
		s_isp_waited = 0;''')

open(path, 'w', newline='').write(s)
