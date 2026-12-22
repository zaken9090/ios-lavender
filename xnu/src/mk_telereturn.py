"""lavender: the telephoto's unused buffers go back with its channel number (patch 1578).

Leaving a mode that runs both back cameras (Photo, Portrait) took 2.3 s more than leaving a one-camera mode: after
StopCamera(1) and ReturnAllUnusedBuffers(1) H10ISP waited its whole 2001 x 1 ms for the telephoto receiver's buffers, though
every one of them had been sent back (lv_isp_acct: 33 of 33). The completions of 1446 carry {0, 0, surface}: the second word
is the channel in a frame's completion, and for the telephoto's buffers it said channel 0.

Now it is the buffer's channel. lv_isp_retch=0: as before.

usage: python mk_telereturn.py XNU_TREE   (after mk_lingerrace.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''		io_user_reference_t a[3] = { 0, 0, back[i].sid };
		(void)isp_send_async(ref, a, 3);
	}
	return n;
''', '''		/* lavender (mk_telereturn.py): the second word names the channel, as in a frame's completion */
		static uint32_t retch = ~0u;
		if (retch == ~0u) {
			retch = 1;
			(void)PE_parse_boot_argn("lv_isp_retch", &retch, sizeof(retch));
		}
		io_user_reference_t a[3] = { 0, retch ? tch : 0, back[i].sid };
		(void)isp_send_async(ref, a, 3);
	}
	return n;
''')
open(p, 'w', newline='').write(s)
