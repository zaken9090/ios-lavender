"""lavender: space between the two planes the hardware ISP writes.

The VFE's luma writer goes 128 bytes past its plane's end. The chroma plane began right there, so its first 64 pairs were always
the same foreign value (Cb 0x17, Cr 0x10: green). The front camera's frame is turned by 180 degrees on its way into iOS's surface:
there they are the last pairs of the last row. The Live Photo movie's stabiliser shifts and turns the frame, which brought them
into the movie's last rows, and the photo viewer, which plays the movie when a photo comes up, left a green line at the edge.

The chroma plane now begins 4 KB after the luma plane's end.

boot-arg: lv_vfe_gap=0: as before.

usage: python mk_vfegap.py XNU_TREE (after mk_m2sinplace.py)
"""
import sys

tree = sys.argv[1]


def patch(path, edits):
    s = open(path, newline='').read()
    for old, new, count in edits:
        assert s.count(old) == count, (path, s.count(old), old[:90])
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/bsd/dev/sweet_cam.c', [
    ('#define VF_BUF          (2048u * 1536u * 3u / 2u)\n',
     '''#define VF_GAP          4096u                   /* (mk_vfegap.py) between the planes: the luma's writer goes past its end */
#define VF_BUF          (2048u * 1536u * 3u / 2u + VF_GAP)
''', 1),
    ('''/* write master n: frame based, a w x h plane at pa (ping = pong) */
''', '''/* lavender (mk_vfegap.py): where the chroma plane begins */
uint32_t lv_cam_vfe_chroma(uint32_t w, uint32_t h);
uint32_t
lv_cam_vfe_chroma(uint32_t w, uint32_t h)
{
	static int gap = -1;
	if (gap < 0) {
		int v = 1;
		(void)PE_parse_boot_argn("lv_vfe_gap", &v, sizeof(v));
		gap = v != 0 ? (int)VF_GAP : 0;
	}
	return w * h + (uint32_t)gap;
}

/* write master n: frame based, a w x h plane at pa (ping = pong) */
''', 1),
    ('w * h * 3 / 2 > VF_BUF ||', 'w * h * 3 / 2 + VF_GAP > VF_BUF ||', 1),
    ('vf_wm(3, vf_pa[0] + w * h, w', 'vf_wm(3, vf_pa[0] + lv_cam_vfe_chroma(w, h), w', 1),
    ('vf_wm_addr(3, vf_pa[vf_prog] + vf_w * vf_h, ', 'vf_wm_addr(3, vf_pa[vf_prog] + lv_cam_vfe_chroma(vf_w, vf_h), ', 1),
])
patch(f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('extern "C" bool lv_cam_cpp_end(void);\n',
     '''extern "C" bool lv_cam_cpp_end(void);
extern "C" uint32_t lv_cam_vfe_chroma(uint32_t w, uint32_t h);  /* (mk_vfegap.py) the chroma plane's offset */
''', 1),
    ('withAddressRange(pa, 2048u * 1536u * 3u / 2u,', 'withAddressRange(pa, 2048u * 1536u * 3u / 2u + 4096u,', 1),
    ('const uint8_t *const srcc = src + (uint64_t)fw * fh;',
     '''const uint32_t coff = lv_cam_vfe_chroma(fw, fh);
	const uint8_t *const srcc = src + coff;''', 1),
    ('{ pa, pa + (uint64_t)fw * fh, ', '{ pa, pa + coff, ', 2),
    ('cpp ? fw * fh : fw * fh * 3 / 2);', 'cpp ? fw * fh : coff + fw * fh / 2);', 1),
])
