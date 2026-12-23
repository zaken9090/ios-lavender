"""lavender: the hardware preview's first frames after a start are not handed on (patch 1605).

Seen with lv:shotms (2026-12-23): 0.65-0.95 s after the change from Time-lapse on the front camera to Slo-mo the
panel showed, for several frames, a picture of the FRONT camera drawn the back camera's way (so mirrored: the
user's "first frame is the front camera upside down"), then the back camera's. Held frames with such a picture:
8 of 24 on kernels without this patch (runs q22e22, q22e23, and q22e28 = this kernel with lv_vfe_skip=0), 0 of 8
with it (q22e27). (0 of 8 too without the patch but with the noise reduction off, q22e24: at 60 frames a second
the noise reduction's pipeline shows a frame one tick later and its first one twice - or chance.)

The preview ring's buffers keep the last session's pictures: a buffer must have been taken as the newest whole
frame before the hardware had written this session's picture into it. The frame-done
interrupts right after the pixel path is put on (the write masters are switched on at the first register update,
while a frame runs) are the ones that can do that; which of them it is was not looked at further.

The same thing is the "first frame with artifacts" at Photo <-> Video (2026-12-24): the two modes' pictures have
another row length (1664 x 1244 and 2000 x 1116), so the last session's picture read as this session's is fine
vertical streaks over the whole preview, leaning one way at Photo -> Video and the other way back, with a green
band where the old picture ends. Held frames with streaks: 14 of some 110 on kernels without this patch, 2 of 16
on this kernel with lv_vfe_skip=0 (q22e38), 0 of 40 with it (q22e29-q22e39). (It was first taken for the blurred
snapshot drawn wrong by the compositor: the GL traces of the switch show nothing of the kind.)

New: the first lv_vfe_skip (2) finished frames after each start of the pixel path are not made the newest
frame. The frame tick has the raw path's picture for those (the CPU converts it, as before the first hardware
frame), so the first picture comes no later. lv_vfe_skip=0: as before.

usage: python mk_vfskip.py XNU_TREE   (after mk_aftap.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new, n in pairs:
        assert s.count(old) == n, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(tree + '/bsd/dev/sweet_cam.c', [(
    '''static volatile uint32_t vf_latest = ~0u, vf_hold = ~0u, vf_seq;
''',
    '''static volatile uint32_t vf_latest = ~0u, vf_hold = ~0u, vf_seq;
/* (mk_vfskip.py) lv_vfe_skip: so many finished frames after a start are not handed on; those left of them */
static uint32_t vf_skip = 2, vf_skip_left, vf_skipped;
''', 1), (
    '''			(void)PE_parse_boot_argn("lv_vfe_nb", &vf_nb, sizeof(vf_nb));
''',
    '''			(void)PE_parse_boot_argn("lv_vfe_nb", &vf_nb, sizeof(vf_nb));
			(void)PE_parse_boot_argn("lv_vfe_skip", &vf_skip, sizeof(vf_skip));     /* (mk_vfskip.py) */
''', 1), (
    '''	vf_on = 1;
	vf_first = 1;
	vf_ydone = 0;
''',
    '''	vf_skip_left = vf_skip;                         /* (mk_vfskip.py) before the interrupt can see it */
	vf_on = 1;
	vf_first = 1;
	vf_ydone = 0;
''', 1), (
    '''	if ((s0 & (1u << 11)) && vf_ydone && vf_cur < VF_NB) {  /* Y and CbCr of the frame are in its buffer */
		vf_ydone = 0;
		vf_latest = vf_cur;
''',
    '''	if ((s0 & (1u << 11)) && vf_ydone && vf_cur < VF_NB && vf_skip_left != 0) {
		vf_ydone = 0;                           /* (mk_vfskip.py) a frame of the start: not handed on */
		vf_skip_left--;
		vf_skipped++;
	} else
	if ((s0 & (1u << 11)) && vf_ydone && vf_cur < VF_NB) {  /* Y and CbCr of the frame are in its buffer */
		vf_ydone = 0;
		vf_latest = vf_cur;
''', 1), (
    '''	printf("LV VFE: pixel path off (%u frames)\\n", vf_frames);
''',
    '''	printf("LV VFE: pixel path off (%u frames, %u of the starts not handed on)\\n", vf_frames, vf_skipped);
''', 1),
])
print('mk_vfskip: ok')
