"""lavender: the hardware ISP's newest picture is not the next one to be written over (patch 1600).

VFE0 writes the preview into a ring of three buffers (mk_vfepix.py). At a start of frame the driver names the
buffer for the frame after the one that begins, and it took the first that was neither written now nor held by
LavenderIsp - which is the newest whole frame whenever the frame tick has not taken it yet (it takes it 2 ms
after the frame is done, the choice is made before). The tick then reads a buffer that the sensor writes again
one frame period later: 33 ms at 30 frames a second, 16.6 ms at 60. A tick that reads late or long (Panorama: the
preview's CPP job waits for the 12 MP one, some 25 ms from the take to the end, and the tick runs free of the
sensor at 27 frames a second; Slo-mo on a thermally limited CPU: 15 ms of 16.6) shows the top of a later frame
over the rest of its own - a tear, seen when the phone moves.

New: a ring of four, and the next buffer is neither the one written now, nor the newest whole frame, nor the one
held (as the raw ring chooses, cam_buf_next). One more 4.7 MB of the GPU pool while the camera is on.
lv_vfe_nb=3: three buffers and the old choice.

usage: python mk_vfring.py XNU_TREE   (after mk_afkeep.py)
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
    '''#define VF_NB           3
''',
    '''#define VF_NB           4                       /* (mk_vfring.py) the most; vf_nb of them are used */
static uint32_t vf_nb = 4;                      /* lv_vfe_nb: 3 = three buffers, the newest frame not spared (as before) */
''', 1), (
    '''	for (uint32_t i = 0; i < VF_NB; i++) {
		if (vf_pa[i] == 0) {
			void *va = NULL;
			uint64_t pa = topaz_gpu_pool_alloc(VF_BUF, &va);
''',
    '''	{
		static bool read;               /* (mk_vfring.py) */
		if (!read) {
			read = true;
			(void)PE_parse_boot_argn("lv_vfe_nb", &vf_nb, sizeof(vf_nb));
			vf_nb = vf_nb < 3 ? 3 : vf_nb > VF_NB ? VF_NB : vf_nb;
		}
	}
	for (uint32_t i = 0; i < vf_nb; i++) {
		if (vf_pa[i] == 0) {
			void *va = NULL;
			uint64_t pa = topaz_gpu_pool_alloc(VF_BUF, &va);
''', 1), (
    '''static uint32_t
vf_next(uint32_t cur)                   /* the next buffer: not the one written now, not the one LavenderIsp holds */
{
	for (uint32_t k = 1; k <= VF_NB; k++) {
		uint32_t n = (cur == ~0u ? 0 : cur + k) % VF_NB;
		if (n != cur && n != vf_hold) {
			return n;
		}
	}
	return 0;
}
''',
    '''/* the next buffer: not the one written now, not the newest whole frame (mk_vfring.py: the frame tick takes it a
 * moment later), not the one LavenderIsp holds */
static uint32_t
vf_next(uint32_t cur)
{
	const uint32_t latest = vf_nb > 3 ? vf_latest : ~0u, hold = vf_hold;
	for (uint32_t k = 1; k <= vf_nb; k++) {
		uint32_t n = (cur == ~0u ? 0 : cur + k) % vf_nb;
		if (n != cur && n != latest && n != hold) {
			return n;
		}
	}
	for (uint32_t k = 1; k <= vf_nb; k++) {
		uint32_t n = (cur == ~0u ? 0 : cur + k) % vf_nb;
		if (n != cur && n != hold) {
			return n;
		}
	}
	return 0;
}
''', 1),
])
print('mk_vfring: ok')
