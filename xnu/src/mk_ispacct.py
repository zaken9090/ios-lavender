"""lavender DIAG: which buffers H10ISP sent and never got back (lv_isp_acct=1; test branch only).

Every buffer of selector 6 is remembered (surface, pool, refcon, time); a completion that names the surface forgets it.
At ReturnAllUnusedBuffers the ones that are neither completed nor in the queue are printed, and the queue by pool and refcon.

usage: python mk_ispacct.py XNU_TREE   (after mk_lingerrace.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''static IOReturn
isp_send_async(OSAsyncReference64 ref, io_user_reference_t *a, UInt32 n)
{
	return AppleH10CamInUserClient::sendFrame(ref, a, n);
}
''', '''/* lavender DIAG (mk_ispacct.py): the buffers sent to us and not called back yet */
#define ISP_NACCT 256
static struct { uint32_t sid, pool, ms; uint64_t refcon; } s_acct[ISP_NACCT];
static IOSimpleLock *s_acct_lock;
static uint32_t s_acct_on, s_acct_lost;

static void
isp_acct_add(uint32_t sid, uint32_t pool, uint64_t refcon)
{
	if (s_acct_lock == NULL || sid == 0) {
		return;
	}
	IOSimpleLockLock(s_acct_lock);
	int at = -1;
	for (int i = 0; i < ISP_NACCT; i++) {
		if (s_acct[i].sid == sid) {
			at = i;
			break;
		}
		if (at < 0 && s_acct[i].sid == 0) {
			at = i;
		}
	}
	if (at >= 0) {
		s_acct[at].sid = sid;
		s_acct[at].pool = pool;
		s_acct[at].refcon = refcon;
		s_acct[at].ms = isp_ms();
	} else {
		s_acct_lost++;
	}
	IOSimpleLockUnlock(s_acct_lock);
}

static IOReturn
isp_send_async(OSAsyncReference64 ref, io_user_reference_t *a, UInt32 n)
{
	if (s_acct_lock != NULL) {
		IOSimpleLockLock(s_acct_lock);
		for (UInt32 k = 2; k < n; k++) {
			for (int i = 0; i < ISP_NACCT && a[k] != 0; i++) {
				if (s_acct[i].sid == (uint32_t)a[k]) {
					s_acct[i].sid = 0;
				}
			}
		}
		IOSimpleLockUnlock(s_acct_lock);
	}
	return AppleH10CamInUserClient::sendFrame(ref, a, n);
}
''')
sub('''		IOLockLock(s_isp_lock);
		s_isp_back++;
		b.gen = s_isp_gen[ISP_TCH(b.pool)];     /* (mk_ispreturn.py) */
''', '''		IOLockLock(s_isp_lock);
		if (s_acct_on == 0) {                   /* lavender DIAG (mk_ispacct.py) */
			uint32_t on = 0;
			(void)PE_parse_boot_argn("lv_isp_acct", &on, sizeof(on));
			s_acct_on = on != 0 ? 2 : 1;
			if (on != 0) {
				s_acct_lock = IOSimpleLockAlloc();
			}
		}
		isp_acct_add(b.sid, b.pool, b.refcon);
		s_isp_back++;
		b.gen = s_isp_gen[ISP_TCH(b.pool)];     /* (mk_ispreturn.py) */
''')
sub('''		LOG("t=%u gave back %u buffers (ReturnAllUnusedBuffers)", isp_ms(), isp_return_all(a0 == 1 ? 1 : 0));
''', '''		LOG("t=%u gave back %u buffers (ReturnAllUnusedBuffers)", isp_ms(), isp_return_all(a0 == 1 ? 1 : 0));
		if (s_acct_lock != NULL) {              /* lavender DIAG (mk_ispacct.py) */
			static struct { uint32_t sid, pool, ms; uint64_t refcon; } out[ISP_NACCT];
			uint32_t no = 0, shown = 0, inq = 0;
			IOSimpleLockLock(s_acct_lock);
			for (int i = 0; i < ISP_NACCT; i++) {
				if (s_acct[i].sid != 0) {
					out[no].sid = s_acct[i].sid;
					out[no].pool = s_acct[i].pool;
					out[no].ms = s_acct[i].ms;
					out[no++].refcon = s_acct[i].refcon;
				}
			}
			IOSimpleLockUnlock(s_acct_lock);
			for (uint32_t i = 0; i < no; i++) {
				bool q = false;
				IOLockLock(s_isp_lock);
				for (uint32_t j = 0; j < s_isp_nbuf && !q; j++) {
					q = s_isp_buf[j].sid == out[i].sid;
				}
				IOLockUnlock(s_isp_lock);
				if (q) {
					inq++;
					if (ISP_TCH(out[i].pool) == (a0 == 1 ? 1u : 0u) || (out[i].refcon & 0xfff) == 0) {
						LOG("acct: still queued: surface %u pool %u refcon ..%05llx", out[i].sid, out[i].pool,
						    (unsigned long long)(out[i].refcon & 0xfffff));
					}
				} else if (shown++ < 24) {
					LOG("acct: NOT called back and not queued: surface %u pool %u refcon ..%05llx, sent %u ms ago", out[i].sid,
					    out[i].pool, (unsigned long long)(out[i].refcon & 0xfffff), isp_ms() - out[i].ms);
				}
			}
			LOG("acct: channel %u: %u sent and not called back, %u of them queued (table overflow %u)", a0 == 1 ? 1u : 0u, no, inq,
			    s_acct_lost);
		}
''')
open(p, 'w', newline='').write(s)
