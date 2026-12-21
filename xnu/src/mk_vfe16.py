"""lavender: the hardware ISP for a width that is not a multiple of 16 (patch 1565).

With the telephoto channel on (lv_cam_tele=1: Photo, Square, Portrait) iOS asks the back camera's picture at 1656 x 1240. The
pixel path's scaler writes widths of a multiple of 16 only, so every such frame went by the CPU (five bands, ~2.5 cores more, no
noise reduction): the camera lagged and grew warm in those modes. Now the pixel path makes the next width (1664) when the
surface's rows have room for it (their bytes a line are 1664 here); the last columns land in the rows' padding. The picture keeps
its shape: the window on the sensor grows by as much (or, without room beside it, loses a few lines above and below), so the
surface shows all but ~0.5 % of what it showed.

usage: python mk_vfe16.py XNU_TREE (after mk_vfepix.py and mk_ispdual.py)
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''		(void)PE_parse_boot_argn("lv_vfe_video", &s_vfe_video, sizeof(s_vfe_video));
	}
	if (!lv_cam_vfe_enabled() || (W & 15) != 0 || W > 2560 || (!full && !s_vfe_video)) {''',
    '''		(void)PE_parse_boot_argn("lv_vfe_video", &s_vfe_video, sizeof(s_vfe_video));
		(void)PE_parse_boot_argn("lv_vfe_w16", &s_vfe_w16, sizeof(s_vfe_w16));
	}
	/* lavender (mk_vfe16.py): a width not of 16s (1656 with the telephoto on): the next one, into the rows' padding */
	if ((W & 15) != 0 && s_vfe_w16 != 0 && !front && W < 2560) {
		const uint32_t Wp = (W + 15) & ~15u;
		if (yp->bytesPerRow < Wp || cp->bytesPerRow < Wp ||
		    (s_job.va2 != NULL && (s_job.yp2->bytesPerRow < Wp || s_job.cp2->bytesPerRow < Wp))) {
			return false;
		}
		const uint32_t cw = (uint32_t)((uint64_t)rwu * Wp / W) & ~1u;
		if (rx0 + cw <= rw) {
			rwu = cw;
		} else {
			const uint32_t ch = (uint32_t)((uint64_t)rhu * W / Wp) & ~1u;
			ry0 += ((rhu - ch) / 2) & ~1u;
			rhu = ch;
		}
		W = Wp;
	}
	if (!lv_cam_vfe_enabled() || (W & 15) != 0 || W > 2560 || (!full && !s_vfe_video)) {''')
sub('''static bool
isp_vfe_fill(const uint8_t *raw,''', '''static uint32_t s_vfe_w16 = 1;  /* lavender (mk_vfe16.py) lv_vfe_w16=0: such widths by the CPU */

static bool
isp_vfe_fill(const uint8_t *raw,''')
open(p, 'w', newline='\n').write(s)
print('mk_vfe16: ok')
