r"""lavender: the video mode's frames - the SecondaryScaler output gets a pool of its own (patch 1426).

In video H10ISP turns the PrimaryScaler off and takes its frames from the SecondaryScaler (ops 0x816, 0x80c, 0xb09).
That output's firmware pool id is sCIspCameraConfig +0x5c (the IntermediateTap's +0x50); both were 0, the
metadata pool's id, so H10ISP refused to add the pool (addBufferPoolToFrameReceiver: duplicate id) and sent only
metadata buffers: no frame ever went out and iOS restarted the session every ~2.5 s (a blurred, frozen preview).

Now the config gives SecondaryScaler pool 4 and IntermediateTap pool 5. The frame tick pairs metadata (pool 0) with
a PrimaryScaler image (pool 1) or a SecondaryScaler image (pool 4); when both outputs are on, one completion carries
metadata + both images. The conversion takes a centred crop of the raw frame with the output's aspect (16:9 video
from the 4:3 sensor mode) instead of stretching it.

usage: python mk_ispvideo.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, s.count(old), old[:70])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch('iokit/Kernel/arm/LavenderIsp.cpp', [
# the pool ids
('''	isp_put32(b, len, at + 0x54, 2);                /* (mk_ispstill.py) still image pool id */
''', '''	isp_put32(b, len, at + 0x54, 2);                /* (mk_ispstill.py) still image pool id */
	isp_put32(b, len, at + 0x5c, 4);                /* lavender (mk_ispvideo.py): SecondaryScaler pool id (video) */
	isp_put32(b, len, at + 0x50, 5);                /* (mk_ispvideo.py) IntermediateTap pool id */
'''),
# the crop: job fields
('''	uint32_t rw, rh, rs, W, H, front, full, bands;
''', '''	uint32_t rw, rh, rs, W, H, front, full, bands;
	uint32_t ry0, rhu;                      /* lavender (mk_ispvideo.py): the raw rows used (the output's aspect) */
'''),
('''	const uint32_t W = s_job.W, H = s_job.H, rs = s_job.rs, rh = s_job.rh;
''', '''	const uint32_t W = s_job.W, H = s_job.H, rs = s_job.rs;
'''),
('''		uint32_t ry = ((uint64_t)y * rh / H) & ~1u;
''', '''		uint32_t ry = (s_job.ry0 + (uint32_t)((uint64_t)y * s_job.rhu / H)) & ~1u;     /* (mk_ispvideo.py) */
'''),
('''	static uint32_t colw;
	if (W > 4096) {
		W = 4096;
	}
	if (colw != W || s_colb[W - 1] == 0) {
		for (uint32_t x = 0; x < W; x++) {
			uint32_t rx = ((uint64_t)x * rw / W) & ~1u;''', '''	static uint32_t colw, colk;
	if (W > 4096) {
		W = 4096;
	}
	/* lavender (mk_ispvideo.py): a centred crop of the raw frame with the output's aspect (16:9 video from 4:3) */
	uint32_t rwu = rw, rhu = rh;
	if ((uint64_t)W * rh > (uint64_t)H * rw) {
		rhu = (uint32_t)((uint64_t)rw * H / W);
	} else if ((uint64_t)W * rh < (uint64_t)H * rw) {
		rwu = (uint32_t)((uint64_t)rh * W / H);
	}
	const uint32_t rx0 = ((rw - rwu) / 2) & ~1u, ry0 = ((rh - rhu) / 2) & ~1u;
	if (colw != W || colk != (rx0 << 16 | rwu) || s_colb[W - 1] == 0) {
		colk = rx0 << 16 | rwu;
		for (uint32_t x = 0; x < W; x++) {
			uint32_t rx = (rx0 + (uint32_t)((uint64_t)x * rwu / W)) & ~1u;'''),
('''	s_job.W = W;
	s_job.H = H;
''', '''	s_job.W = W;
	s_job.H = H;
	s_job.ry0 = ry0;                        /* (mk_ispvideo.py) */
	s_job.rhu = rhu;
'''),
# one more image of another pool
('''/* (mk_ispstill.py) a still: the camera frame scaled into the still surface, metadata marking a one-frame bracket */''',
'''/* lavender (mk_ispvideo.py): one image of pool pi out of the queue (a second output of the same frame) */
static bool
isp_take_img(uint32_t pi, struct isp_buf *bi)
{
	IOLockLock(s_isp_lock);
	bool go = false;
	for (uint32_t i = 0; i < s_isp_nbuf && !go; i++) {
		if (s_isp_buf[i].pool == pi && isp_is_picture(s_isp_buf[i].fmt)) {
			*bi = s_isp_buf[i];
			for (uint32_t j = i; j + 1 < s_isp_nbuf; j++) {
				s_isp_buf[j] = s_isp_buf[j + 1];
			}
			s_isp_nbuf--;
			go = true;
		}
	}
	IOLockUnlock(s_isp_lock);
	return go;
}

/* (mk_ispstill.py) a still: the camera frame scaled into the still surface, metadata marking a one-frame bracket */'''),
# the frame tick
('''	bool go = isp_take_pair(1, 0, &bi, &bm);
	/* lavender (mk_ispsesslog.py)''', '''	bool go = isp_take_pair(1, 0, &bi, &bm);
	/* lavender (mk_ispvideo.py): the SecondaryScaler's image (pool 4, video) with the primary's, or alone */
	struct isp_buf b2;
	bool two = go && isp_take_img(4, &b2);
	if (!go) {
		go = isp_take_pair(4, 0, &bi, &bm);
	}
	/* lavender (mk_ispsesslog.py)'''),
('''			if (mean < 0) {
				isp_fill_pattern(si, fno);      /* (no camera frame yet: the pattern) */
			} else if''', '''			if (two) {
				SweetSurface *s2 = sweet_surface_copy(b2.sid);    /* (mk_ispvideo.py) the second output */
				if (s2 != NULL && (mean < 0 || isp_fill_camera(s2) < 0)) {
					isp_fill_pattern(s2, fno);
				}
				OSSafeReleaseNULL(s2);
			}
			if (mean < 0) {
				isp_fill_pattern(si, fno);      /* (no camera frame yet: the pattern) */
			} else if'''),
('''		io_user_reference_t a[4] = { fno, 0, bm.sid, bi.sid };
		IOReturn r = isp_send_async(ref, a, 4);
		if (++s_isp_sent''', '''		io_user_reference_t a[5] = { fno, 0, bm.sid, bi.sid, two ? b2.sid : 0 };
		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
		if (++s_isp_sent'''),
])
