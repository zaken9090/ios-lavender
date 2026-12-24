"""lavender: a frame's buffer is given to the write master's idle address, not to both.

A write master has two addresses, ping and pong, and writes its frames to them by turns. The live thread gave the
next frame's buffer to both at once, when its poll (every 2 ms, later when a sensor write was on the bus) saw the start of
frame: the write master went over to the new buffer in the middle of the frame it was writing, so many rows down as
the poll was late. Every picture was the top of one sensor frame over the rest of the frame before, with the seam along
the sensor's rows: a vertical tear in a portrait preview when the camera moves or the exposure changes, widest in
Panorama, where the exposure write falls on the start of frame.

Now the address the frame in progress does not use (0x338: the one written now, a bit a write master) gets the buffer:
the next frame takes it whole, however late the poll is within the frame. The hardware ISP's two write masters
(lv_vfe_pp) and the raw path's (lv_rdi_pp): 1 the idle address (default), 0 both as before, 2 the other one (a test).

usage: python mk_vfepp.py XNU_TREE (after mk_bandjob.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/bsd/dev/sweet_cam.c', [
    ('''static void
vf_wm(vm_offset_t vb, uint32_t n, uint64_t pa, uint32_t w, uint32_t h, uint32_t ub)
{
''', '''/*
 * lavender (mk_vfepp.py): the next frame's buffer: to the address the frame in progress does not use (0x338 bit n: the
 * second one, pong, is written now). Both at once made the write master change buffers in the middle of a frame.
 */
static uint32_t vf_pp = 1, cam_rdi_pp = 1;      /* lv_vfe_pp, lv_rdi_pp: 0 both addresses, 2 the one in use */

static void
vf_wm_next(vm_offset_t vb, uint32_t n, uint64_t pa, uint32_t size)
{
	const uint32_t b = 0xa0 + 0x2c * n;
	if (vf_pp == 0) {
		vf_wm_addr(vb, n, pa, size);
		return;
	}
	const bool ping = (((rd(vb, 0x338) >> n) & 1) != 0) == (vf_pp == 1);
	wr(vb, b + (ping ? 0x04 : 0x0c), (uint32_t)pa);
	wr(vb, b + (ping ? 0x08 : 0x10), (uint32_t)pa + size);
}

static void
vf_wm(vm_offset_t vb, uint32_t n, uint64_t pa, uint32_t w, uint32_t h, uint32_t ub)
{
'''),
    ('''			(void)PE_parse_boot_argn("lv_vfe_skip", &vf_skip, sizeof(vf_skip));     /* (mk_vfskip.py) */
''', '''			(void)PE_parse_boot_argn("lv_vfe_skip", &vf_skip, sizeof(vf_skip));     /* (mk_vfskip.py) */
			(void)PE_parse_boot_argn("lv_vfe_pp", &vf_pp, sizeof(vf_pp));           /* (mk_vfepp.py) */
'''),
    ('''		vf_wm_addr(cr_vfe, 2, vf_pa[vf_prog], vf_w * vf_h);
		vf_wm_addr(cr_vfe, 3, vf_pa[vf_prog] + lv_cam_vfe_chroma(vf_w, vf_h), vf_w * vf_h / 2);
''', '''		vf_wm_next(cr_vfe, 2, vf_pa[vf_prog], vf_w * vf_h);                     /* (mk_vfepp.py) */
		vf_wm_next(cr_vfe, 3, vf_pa[vf_prog] + lv_cam_vfe_chroma(vf_w, vf_h), vf_w * vf_h / 2);
'''),
    ('''	(void)PE_parse_boot_argn("lv_vfe_pix", &vf_en, sizeof(vf_en));    /* lavender (mk_vfepix.py) */
''', '''	(void)PE_parse_boot_argn("lv_vfe_pix", &vf_en, sizeof(vf_en));    /* lavender (mk_vfepix.py) */
	(void)PE_parse_boot_argn("lv_rdi_pp", &cam_rdi_pp, sizeof(cam_rdi_pp));    /* lavender (mk_vfepp.py) */
'''),
    ('''			wr(cr_vfe, 0x0a4, (uint32_t)cr_bufs_pa[bprog]);
			wr(cr_vfe, 0x0ac, (uint32_t)cr_bufs_pa[bprog]);
			wr(cr_vfe, 0x4ac, 2);
''', '''			if (cam_rdi_pp == 0) {
				wr(cr_vfe, 0x0a4, (uint32_t)cr_bufs_pa[bprog]);
				wr(cr_vfe, 0x0ac, (uint32_t)cr_bufs_pa[bprog]);
			} else {                        /* lavender (mk_vfepp.py): the idle address only */
				const bool ping = ((rd(cr_vfe, 0x338) & 1) != 0) == (cam_rdi_pp == 1);
				wr(cr_vfe, ping ? 0x0a4 : 0x0ac, (uint32_t)cr_bufs_pa[bprog]);
			}
			wr(cr_vfe, 0x4ac, 2);
'''),
])
print('mk_vfepp: ok')
