r"""lavender: one conversion for both outputs of a frame (patch 1452).

During video and slo-mo H10ISP gets each frame twice: the primary scaler's image (preview) and the secondary
scaler's (video, pool 4). Both were converted from the raw frame separately, ~10 ms each at 1920x1080 on four
cores: at most ~50 frames/s with the sensor at 120 (run hf1214a). When the two images have the same size and
pixel format the bands now write every finished row into both, so the raw frame is converted once. Boot-arg
lv_cam_dual=0: two conversions as before.

usage: python mk_ispdual.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	uint32_t ax0, ax1, ay0, ay1;            /* (mk_afios.py) the AF window in output pixels */
} s_job;''', '''	uint32_t ax0, ax1, ay0, ay1;            /* (mk_afios.py) the AF window in output pixels */
	uint8_t *va2;                           /* lavender (mk_ispdual.py): a second image of the same size and format */
	const struct sweet_surface_plane *yp2, *cp2;
} s_job;
static SweetSurface *s_twin;            /* (mk_ispdual.py) the second image the next conversion may fill too */
static bool s_twin_done;
static uint32_t s_cam_dual = 1;''')

sub('''		memcpy(yout, yo, W);
		if (cout != NULL) {
			memcpy(cout, co, W);
		}''', '''		memcpy(yout, yo, W);
		if (cout != NULL) {
			memcpy(cout, co, W);
		}
		if (s_job.va2 != NULL) {                /* (mk_ispdual.py) the same rows into the second image */
			memcpy(s_job.va2 + s_job.yp2->offset + (uint64_t)y * s_job.yp2->bytesPerRow, yo, W);
			if (cout != NULL) {
				memcpy(s_job.va2 + s_job.cp2->offset + (uint64_t)(y / 2) * s_job.cp2->bytesPerRow, co, W);
			}
		}''')

sub('''	s_job.front = front;
	s_job.full = full;''', '''	s_job.front = front;
	s_job.full = full;
	/* lavender (mk_ispdual.py): a second image with the same planes: filled by the same pass */
	s_job.va2 = NULL;
	s_twin_done = false;
	if (s_twin != NULL && s_twin != s && s_twin->planeCount >= 2 && s_twin->pixelFormat == s->pixelFormat &&
	    s_twin->planes[0].width == yp->width && s_twin->planes[0].height == yp->height &&
	    s_twin->planes[1].width == cp->width && s_twin->planes[1].height == cp->height) {
		s_job.va2 = (uint8_t *)s_twin->kernelAddress();
		s_job.yp2 = &s_twin->planes[0];
		s_job.cp2 = &s_twin->planes[1];
	}''')

sub('''	sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	sweet_surface_touch(s);''', '''	sweet_dcache_flush((vm_offset_t)(va + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	sweet_surface_touch(s);
	if (s_job.va2 != NULL) {                        /* (mk_ispdual.py) */
		const struct sweet_surface_plane *y2 = s_job.yp2, *c2 = s_job.cp2;
		sweet_dcache_flush((vm_offset_t)(s_job.va2 + y2->offset), (unsigned)(c2->offset + (uint64_t)c2->bytesPerRow * c2->height -
		    y2->offset));
		sweet_surface_touch(s_twin);
		s_job.va2 = NULL;
		s_twin_done = true;
	}''')

sub('''			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;''', '''			/* lavender (mk_ispdual.py): the video image, filled by the same conversion when it can be */
			SweetSurface *s2d = two ? sweet_surface_copy(b2.sid) : NULL;
			s_twin = s_cam_dual ? s2d : NULL;
			s_twin_done = false;
			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
			s_twin = NULL;''')

sub('''			if (two) {
				SweetSurface *s2 = sweet_surface_copy(b2.sid);    /* (mk_ispvideo.py) the second output */
				if (s2 != NULL && (mean < 0 || isp_fill_camera(s2) < 0)) {
					isp_fill_pattern(s2, fno);
				}
				OSSafeReleaseNULL(s2);
			}''', '''			if (two) {
				SweetSurface *s2 = s2d;         /* (mk_ispvideo.py) the second output; (mk_ispdual.py) done already? */
				if (s2 != NULL && !s_twin_done && (mean < 0 || isp_fill_camera(s2) < 0)) {
					isp_fill_pattern(s2, fno);
				}
			}
			OSSafeReleaseNULL(s2d);''')

sub('''	s_isp_fps_arg = PE_parse_boot_argn("lv_isp_fps", &s_isp_fps, sizeof(s_isp_fps));''',
    '''	s_isp_fps_arg = PE_parse_boot_argn("lv_isp_fps", &s_isp_fps, sizeof(s_isp_fps));
	PE_parse_boot_argn("lv_cam_dual", &s_cam_dual, sizeof(s_cam_dual));    /* (mk_ispdual.py) */''')
open(p, 'w', newline='').write(s)
print('ok')
