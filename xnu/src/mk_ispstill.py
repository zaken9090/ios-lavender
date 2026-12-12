"""lavender: H10ISP still photos (patch 1405).

The shutter failed at once (BWStillImageCoordinatorNode: "_flushStillImageRequestWithError: ... -12686"): H10ISP
adds a still-image buffer pool (type 7) at stream start with the id of camera config +0x54 and a still-metadata
pool (type 8) with the id of the channel info (0x10d) +0xb4; both were 0, the metadata pool's id, and the frame
receiver refuses a second pool with an id it has - at the shutter it found no still pool to send buffers from.
Now: preview images pool 1, metadata pool 0, still images pool 2, still metadata pool 3.

At the shutter H10ISP hands over one-shot still buffers (sel 6, entry +0x20 = 2, 4032 wide) and a still-metadata
buffer (pool 3). The frame tick takes the pairs by pool: preview (1 + 0) as before; a still (2 + 3) gets the
current camera frame scaled into the still surface and metadata whose section 2 (offset table at +0x14) says a
one-frame bracket (capture, count 1, last) - how H10ISP tells the frame that completes the still request.
Completion as for preview: args { frame number, 0, metadata surface, image surface } on the still buffer's call.

Line: "LV ISP: t=N still F: image S WxH (pool 2) metadata M (pool 3) -> R in N ms".

usage: python mk_ispstill.py XNU_TREE   (after mk_isp12.py .. mk_ispfast.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''	isp_put32(b, len, at + 0x10, 1);                /* (mk_isp12.py) primary scaler pool id: not the metadata's 0 */
''', '''	isp_put32(b, len, at + 0x10, 1);                /* (mk_isp12.py) primary scaler pool id: not the metadata's 0 */
	isp_put32(b, len, at + 0x54, 2);                /* (mk_ispstill.py) still image pool id */
''')
sub('''			isp_put32(buf, len, 0x68, 0x3ff0);
''', '''			isp_put32(buf, len, 0x68, 0x3ff0);
			isp_put32(buf, len, 0xb4, 3);   /* (mk_ispstill.py) still metadata pool id */
''')

# the tick: pairs by pool
sub('''	IOLockLock(s_isp_lock);
	int img = -1, md = -1;
	for (uint32_t i = 0; i < s_isp_nbuf; i++) {
		if (img < 0 && isp_is_picture(s_isp_buf[i].fmt)) {
			img = (int)i;
		} else if (md < 0 && s_isp_buf[i].fmt == 0) {
			md = (int)i;
		}
	}
	struct isp_buf bi, bm;
	bool go = img >= 0 && md >= 0;
	if (go) {
		bi = s_isp_buf[img];
		bm = s_isp_buf[md];
		/* both leave the queue (H10ISP sends them again in a new sel 6) */
		int hi = img > md ? img : md, lo = img > md ? md : img;
		s_isp_buf[hi] = s_isp_buf[--s_isp_nbuf];
		s_isp_buf[lo] = s_isp_buf[--s_isp_nbuf];
	}
	IOLockUnlock(s_isp_lock);
''', '''	struct isp_buf bi, bm;
	/* (mk_ispstill.py) a still asked for (pools 2 + 3) goes first */
	if (isp_take_pair(2, 3, &bi, &bm)) {
		isp_still(&bi, &bm);
	}
	bool go = isp_take_pair(1, 0, &bi, &bm);
''')

sub('''static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)
{''', '''/* (mk_ispstill.py) one image of pool pi and one metadata buffer of pool pm out of the queue */
static bool
isp_take_pair(uint32_t pi, uint32_t pm, struct isp_buf *bi, struct isp_buf *bm)
{
	IOLockLock(s_isp_lock);
	int img = -1, md = -1;
	for (uint32_t i = 0; i < s_isp_nbuf; i++) {
		if (img < 0 && s_isp_buf[i].pool == pi && isp_is_picture(s_isp_buf[i].fmt)) {
			img = (int)i;
		} else if (md < 0 && s_isp_buf[i].pool == pm && s_isp_buf[i].fmt == 0) {
			md = (int)i;
		}
	}
	bool go = img >= 0 && md >= 0;
	if (go) {
		*bi = s_isp_buf[img];
		*bm = s_isp_buf[md];
		/* both leave the queue (H10ISP sends them again in a new sel 6) */
		int hi = img > md ? img : md, lo = img > md ? md : img;
		s_isp_buf[hi] = s_isp_buf[--s_isp_nbuf];
		s_isp_buf[lo] = s_isp_buf[--s_isp_nbuf];
	}
	IOLockUnlock(s_isp_lock);
	return go;
}

/* (mk_ispstill.py) a still: the camera frame scaled into the still surface, metadata marking a one-frame bracket */
static void
isp_still(const struct isp_buf *bi, const struct isp_buf *bm)
{
	uint32_t fno = ++s_isp_fno;
	uint64_t t0 = mach_absolute_time();
	SweetSurface *si = sweet_surface_copy(bi->sid), *sm = sweet_surface_copy(bm->sid);
	uint32_t w = 0, h = 0;
	if (si != NULL) {
		w = si->width;
		h = si->height;
		if ((s_isp_frames == 2 ? isp_fill_camera(si) : -1) < 0) {
			isp_fill_pattern(si, fno);
		}
	}
	uint64_t now = mach_absolute_time();
	uint8_t *m = sm != NULL ? (uint8_t *)sm->kernelAddress() : NULL;
	if (m != NULL && sm->allocSize >= 0x200) {
		bzero(m, 0x200);
		memcpy(m + 4, &now, 8);
		memcpy(m + 0xc, &fno, 4);
		uint32_t sections = 3, sec2 = 0x100;
		memcpy(m + 0x10, &sections, 4);         /* sections 0, 1 absent (offset 0) */
		memcpy(m + 0x14 + 4 * 2, &sec2, 4);
		m[sec2 + 0xc] = 1;                      /* bracketing capture */
		m[sec2 + 0xd] = 1;                      /* count */
		m[sec2 + 0xe] = 1;                      /* last */
		m[sec2 + 0xf] = 0;                      /* pre-bracketing */
		sweet_dcache_flush((vm_offset_t)m, 0x200);
		sweet_surface_touch(sm);
	}
	OSSafeReleaseNULL(si);
	OSSafeReleaseNULL(sm);
	OSAsyncReference64 ref;
	bzero(ref, sizeof(ref));
	memcpy(ref, bi->ref, sizeof(uint64_t) * (bi->nref < kOSAsyncRef64Count ? bi->nref : kOSAsyncRef64Count));
	ref[kIOAsyncCalloutFuncIndex] = (io_user_reference_t)bi->cb;
	ref[kIOAsyncCalloutRefconIndex] = (io_user_reference_t)bi->refcon;
	io_user_reference_t a[4] = { fno, 0, bm->sid, bi->sid };
	IOReturn r = isp_send_async(ref, a, 4);
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	LOG("t=%u still %u: image %u %ux%u (pool %u) metadata %u (pool %u) -> %#x in %llu ms", isp_ms(), fno, bi->sid, w, h,
	    bi->pool, bm->sid, bm->pool, r, ns / 1000000);
}

static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)
{''')
open(path, 'w', newline='\n').write(s)
print('mk_ispstill: ok')
