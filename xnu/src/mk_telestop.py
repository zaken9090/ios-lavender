"""lavender: the telephoto's stop waits for the frame being made (patch 1578).

The user's reports: a mode "loads longer than usual, a black screen", the switch to the front camera takes seconds. Leaving any
mode that runs both back cameras (Photo, Portrait) took 2.3 s more than leaving a one-camera mode: H10ISP stops the telephoto
stream first (StopCamera 1, ReturnAllUnusedBuffers 1) and then waits up to 2001 x 1 ms for every buffer of that stream to come
back. StopCamera(1) only cleared the channel's bit and returned; the frame tick was usually inside that frame (H10ISP stops
right after a frame), and the telephoto's image and metadata of it came back as a frame after the stop, which the stopped
receiver no longer counts (lv_isp_acct: 2 buffers out at the return, 23 of 23 stops with the 2.3 s wait).

Now StopCamera of one channel of two waits until the tick has sent what it holds (lv_isp_stopwait_ms, default 100: the
longest wait; 0: as before), as the stop of the whole camera always did by the time its sensor stop takes.

usage: python mk_telestop.py XNU_TREE   (after mk_lingerrace.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''	struct isp_buf bi, bm;
	/* (mk_ispstill.py) a still asked for (pools 2 + 3) goes first; lavender (mk_ispstillreq.py): once H10ISP sent
''', '''	struct isp_buf bi, bm;
	s_isp_intick = 1;                       /* lavender (mk_telestop.py) buffers may be out of the queue from here on */
	/* (mk_ispstill.py) a still asked for (pools 2 + 3) goes first; lavender (mk_ispstillreq.py): once H10ISP sent
''')
sub('''			    bi.pool, bm.sid, r, s_isp_back, s_isp_nbuf);
		}
	}
	isp_arm();
}
''', '''			    bi.pool, bm.sid, r, s_isp_back, s_isp_nbuf);
		}
	}
	s_isp_intick = 0;                       /* lavender (mk_telestop.py) */
	isp_arm();
}
''')
sub('''static struct isp_buf s_isp_buf[ISP_NBUF];
''', '''static struct isp_buf s_isp_buf[ISP_NBUF];
static volatile uint32_t s_isp_intick;  /* lavender (mk_telestop.py): the frame tick holds buffers it has not sent yet */
''')
sub('''		IOLockUnlock(s_isp_lock);
		LOG("t=%u channel %u stopped, the other goes on", isp_ms(), c);
''', '''		IOLockUnlock(s_isp_lock);
		/* lavender (mk_telestop.py): the frame in the making goes out before the stop returns */
		uint32_t most = 100, waited = 0;
		(void)PE_parse_boot_argn("lv_isp_stopwait_ms", &most, sizeof(most));
		while (waited < most && s_isp_intick) {
			IOSleep(1);
			waited++;
		}
		LOG("t=%u channel %u stopped, the other goes on (waited %u ms for the frame in the making)", isp_ms(), c, waited);
''')
open(p, 'w', newline='').write(s)
