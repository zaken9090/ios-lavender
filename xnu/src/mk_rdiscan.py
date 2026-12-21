"""lavender: the raw buffer's check at a path's end looks at one byte in 64 (patch 1571).

cam_rdi_off counted the bytes the camera wrote by reading the whole raw buffer (3.7-4.1 MB) a byte at a time. The buffer is in
the GPU pool, not cached: a few hundred ms at every stop of the camera and at every switch between the back and the front one
(the user saw the picture wait). One byte in 64 tells the same (written or not, the mean); the counts are scaled.

usage: python mk_rdiscan.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''	for (uint32_t i = 0; i < RDI_STRIDE * RDI_H; i++) {
		if (b[i] != 0xa5) {
			changed++;
			first = first == ~0u ? i : first;
			last = i;
		}
		sum += b[i];
	}
	uint32_t beyond = 0;
	for (uint32_t i = RDI_STRIDE * RDI_H; i < RDI_BUF; i++) {
		beyond += b[i] != 0xa5;
	}''', '''	for (uint32_t i = 0; i < RDI_STRIDE * RDI_H; i += 64) {      /* lavender (mk_rdiscan.py) one in 64: not cached */
		if (b[i] != 0xa5) {
			changed += 64;
			first = first == ~0u ? i : first;
			last = i;
		}
		sum += 64u * b[i];
	}
	uint32_t beyond = 0;
	for (uint32_t i = RDI_STRIDE * RDI_H; i < RDI_BUF; i += 64) {
		beyond += b[i] != 0xa5 ? 64 : 0;
	}''')
open(p, 'w', newline='\n').write(s)
print('mk_rdiscan: ok')
