"""lavender: the telephoto's face-detection pool gets an id of its own (patch 1578).

The user's reports: a mode "loads longer than usual, a black screen"; the switch to the front camera in Photo takes seconds.
Leaving any mode that runs both back cameras (Photo, Portrait) took 2.3 s more than leaving a one-camera mode (23 of 23):
H10ISPFrameReceiver::stopReceive of the telephoto stream waited its whole 2001 x 1 ms for buffers that never came back
(a thread dump in the wait: usleep <- stopReceive <- H10ISPCaptureStreamStopInternal).

They were the 10 buffers of its face-detection pool. H10ISP takes that pool's id and buffer size from the channel info
(command 0x10d, +0x74 and +0x78), which we left at zero: id 0, 1 x 8 buffers. A receiver refuses a pool id it already has;
channels 0 and 2 have their metadata pool at 0, so there the pool was never made, but the telephoto's metadata pool is 10,
so it got a face-detection pool 0 and sent its 10 buffers. Here pool 0 is the wide camera's metadata: each of them went out
as the metadata buffer of a wide frame, on the wide receiver's reference, which does not know the surface and skips it (and
that frame had a 1 x 8 buffer for its metadata); the telephoto's receiver never saw them again.

Now channel 1's info names pool 15 (ISP_TP + 5, unused) with the metadata's buffer size: the driver takes no buffer of that
pool, the 10 wait in the queue and go back at ReturnAllUnusedBuffers(1).

Boot-arg: lv_isp_fdpool=0: as before; 1 (default): channel 1; 2: every channel (pool 5 for 0 and 2: there H10ISP then makes
the pool and starts its face detection, which has no results here - not tried).

usage: python mk_fdpool.py XNU_TREE   (after mk_lingerrace.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''			isp_put32(buf, len, 0xb4, (a0 == 1 ? ISP_TP : 0) + 3);   /* (mk_ispstill.py) still metadata pool id */
''', '''			isp_put32(buf, len, 0xb4, (a0 == 1 ? ISP_TP : 0) + 3);   /* (mk_ispstill.py) still metadata pool id */
			{
				/* lavender (mk_fdpool.py): the face-detection pool: an id no other pool of the channel has */
				static uint32_t fdpool = ~0u;
				if (fdpool == ~0u) {
					fdpool = 1;
					(void)PE_parse_boot_argn("lv_isp_fdpool", &fdpool, sizeof(fdpool));
				}
				if (fdpool >= 2 || (fdpool == 1 && a0 == 1)) {
					isp_put32(buf, len, 0x74, (a0 == 1 ? ISP_TP : 0) + 5);
					isp_put32(buf, len, 0x78, 0x3ff0);
				}
			}
''')
open(p, 'w', newline='').write(s)
