"""lavender: D22's telephoto channel (patch 1550), step 1 towards Portrait's depth. Off by default (lv_cam_tele=1).

iOS makes the depth of Portrait from two cameras at the back: channel 0 ('rear') and channel 1 ('retl'), joined in its Dual Camera.
Channel 1 was reported as absent. With lv_cam_tele=1 it is there (sensor 0x353, the same configs, relative zoom 2):
- the buffer pools' numbers come from our camera config, so channel 1 gets its own (the back's + 10) and the queue needs no more;
- the two channels start and stop on their own; the sensor runs while one of them does;
- when only channel 1 runs, it is the camera. When both do, channel 1's frames follow channel 0's in the same tick.

usage: python mk_isptele.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b, n=1):
    global s
    assert s.count(a) == n, (s.count(a), a[:90])
    s = s.replace(a, b)


# H10ISP's platform table: of the two without an infrared camera 0xc0 (mk_isp5.py) has no telephoto module, 0xa1 has
sub('''	PE_parse_boot_argn("lv_isp_platform", &s_isp_platform, sizeof(s_isp_platform));
''', '''	{
		uint32_t tele = 0;
		(void)PE_parse_boot_argn("lv_cam_tele", &tele, sizeof(tele));
		s_isp_platform = tele != 0 ? 0xa1 : s_isp_platform;     /* lavender (mk_isptele.py) */
	}
	PE_parse_boot_argn("lv_isp_platform", &s_isp_platform, sizeof(s_isp_platform));
''')
sub('''static uint32_t s_isp_gen;      /* (mk_ispreturn.py) one more at every StopCamera */
''', '''static uint32_t s_isp_gen[2];   /* (mk_ispreturn.py) one more at every StopCamera; lavender (mk_isptele.py): [1] the telephoto's */
/* lavender (mk_isptele.py): the telephoto channel: its pools are the back's + 10 */
#define ISP_TP          10u
#define ISP_TCH(pool)   ((pool) >= ISP_TP && (pool) < 2 * ISP_TP ? 1u : 0u)
static uint32_t s_isp_tele;             /* lv_cam_tele */
static uint32_t s_isp_po;               /* the pools the camera's frames go to: 0, or ISP_TP when the telephoto runs alone */
static volatile uint32_t s_isp_still_req2;      /* stills asked for on the telephoto while both run */
static uint32_t s_isp_meta_ch = ~0u;
static uint32_t s_sync_tag, s_sync_of = 1;      /* both channels: this tick's number, how many frames carry it */
static uint32_t s_isp_master;           /* the channel whose frames the preview shows (SetMaster) */
static bool s_series_tele;              /* the series asked for is the telephoto's, both run */
static bool s_isp_crop2;                /* the picture is the middle half of the sensor's: the telephoto's field */
''')
sub('''	const uint32_t rx0 = ((rw - rwu) / 2) & ~1u, ry0 = ((rh - rhu) / 2) & ~1u;
	/* lavender (mk_cppstill.py)''', '''	if (s_isp_crop2) {                      /* lavender (mk_isptele.py) */
		rwu = (rwu / 2) & ~1u;
		rhu = (rhu / 2) & ~1u;
	}
	const uint32_t rx0 = ((rw - rwu) / 2) & ~1u, ry0 = ((rh - rhu) / 2) & ~1u;
	/* lavender (mk_cppstill.py)''')
sub('static volatile uint32_t s_isp_run;     /* streaming: sel 58 .. sel 59 */',
    'static volatile uint32_t s_isp_run;     /* streaming: sel 58 .. sel 59; bit 1: the telephoto (mk_isptele.py) */')
sub('	while (s_series.i < s_series.of && isp_take_pair(2, 3, &bi, &bm)) {',
    '	while (s_series.i < s_series.of && isp_take_pair(s_isp_po + 2, s_isp_po + 3, &bi, &bm)) {')
sub('''isp_frame_tick(thread_call_param_t, thread_call_param_t)
{
	if (!s_isp_run) {
		return;
	}
''', '''isp_frame_tick(thread_call_param_t, thread_call_param_t)
{
	if (!s_isp_run) {
		return;
	}
	const uint32_t po = s_isp_run == 2 ? ISP_TP : 0;        /* lavender (mk_isptele.py) */
	s_isp_po = po;
	s_isp_crop2 = po != 0;
''')
a = s.index('	if (s_series.n != 0 && isp_has_pair(2, 3)) {    /* (mk_isphdr.py) */')
b = s.index('	/* lavender (mk_ispsesslog.py): no pair for 30 ticks', a)
seg = s[a:b]
for x, y in (('isp_has_pair(2, 3)', 'isp_has_pair(po + 2, po + 3)'), ('isp_take_pair(2, 3, ', 'isp_take_pair(po + 2, po + 3, '),
             ('isp_take_pair(1, 0, ', 'isp_take_pair(po + 1, po, '), ('isp_take_img(4, ', 'isp_take_img(po + 4, '),
             ('isp_take_pair(4, 0, ', 'isp_take_pair(po + 4, po, ')):
    assert x in seg, x
    seg = seg.replace(x, y)
s = s[:a] + seg + s[b:]
sub('''		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
''', '''		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
		if (s_isp_run == 3) {
			isp_second(fno, now, bi.sid);   /* lavender (mk_isptele.py) */
		}
''')
sub('''static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)
{''', '''/* lavender (mk_isptele.py): the telephoto's frame beside the back camera's: the same time stamp, the middle half of its picture */
static void
isp_tele_fill(SweetSurface *d, SweetSurface *w, uint32_t fno)
{
	const struct sweet_surface_plane *dy = &d->planes[0], *dc = &d->planes[1], *y = NULL, *c = NULL;
	const uint8_t *sv = w != NULL ? (const uint8_t *)w->kernelAddress() : NULL;
	uint8_t *dv = (uint8_t *)d->kernelAddress();
	if (s_isp_seen && sv != NULL && dv != NULL && w->planeCount >= 2 && d->planeCount >= 2 && w->pixelFormat == d->pixelFormat) {
		y = &w->planes[0];
		c = &w->planes[1];
		const uint32_t x0 = (y->width / 4) & ~1u, y0 = (y->height / 4) & ~1u;
		const uint32_t g[8] = { y->bytesPerRow, c->bytesPerRow, (y->width / 2) & ~1u, (y->height / 2) & ~1u, dy->bytesPerRow,
			                dc->bytesPerRow, dy->width & ~15u, dy->height & ~1u };
		if (isp_fit(sv + y->offset + (uint64_t)y0 * y->bytesPerRow + x0, sv + c->offset + (uint64_t)(y0 / 2) * c->bytesPerRow + x0,
		    dv + dy->offset, dv + dc->offset, g)) {
			sweet_dcache_flush((vm_offset_t)(dv + dy->offset), (unsigned)(dc->offset + (uint64_t)dc->bytesPerRow * dc->height -
			    dy->offset));
			sweet_surface_touch(d);
			return;
		}
	}
	isp_fill_pattern(d, fno);
}

/* wide: the back camera's picture of this tick */
static void
isp_second(uint32_t fno, uint64_t now, uint32_t wide)
{
	struct isp_buf bi, bm, b2;
	static uint32_t sent;

	if (s_isp_still_req2 != 0 && isp_take_pair(ISP_TP + 2, ISP_TP + 3, &bi, &bm)) {
		s_isp_still_req2--;
		LOG("t=%u telephoto still: image %u", isp_ms(), bi.sid);
		s_isp_crop2 = true;
		s_isp_meta_ch = 1;
		isp_still(&bi, &bm);
		s_isp_meta_ch = ~0u;
		s_isp_crop2 = false;
	}
	bool go = isp_take_pair(ISP_TP + 1, ISP_TP, &bi, &bm);
	const bool two = go && isp_take_img(ISP_TP + 4, &b2);
	if (!go && !isp_take_pair(ISP_TP + 4, ISP_TP, &bi, &bm)) {
		return;
	}
	SweetSurface *si = sweet_surface_copy(bi.sid), *sm = sweet_surface_copy(bm.sid), *s2 = two ? sweet_surface_copy(b2.sid) : NULL;
	SweetSurface *sw = sweet_surface_copy(wide);
	if (si != NULL) {
		isp_tele_fill(si, sw, fno);
	}
	if (s2 != NULL) {
		isp_tele_fill(s2, sw, fno);
	}
	OSSafeReleaseNULL(sw);
	uint8_t *m = sm != NULL ? (uint8_t *)sm->kernelAddress() : NULL;
	if (m != NULL) {
		memcpy(m + 4, &now, 8);
		memcpy(m + 0xc, &fno, 4);
		s_isp_meta_ch = 1;
		uint32_t mlen = isp_motion_fill(m, sm->allocSize, now, si != NULL ? si->width : 0, si != NULL ? si->height : 0);
		s_isp_meta_ch = ~0u;
		sweet_dcache_flush((vm_offset_t)m, mlen);
		sweet_surface_touch(sm);
	}
	if (++sent <= 5 || sent % 300 == 0) {
		LOG("t=%u telephoto frame %u: image %u %ux%u (pool %u) metadata %u", isp_ms(), fno, bi.sid, si ? si->width : 0,
		    si ? si->height : 0, bi.pool, bm.sid);
	}
	OSSafeReleaseNULL(si);
	OSSafeReleaseNULL(sm);
	OSSafeReleaseNULL(s2);
	OSAsyncReference64 ref;
	bzero(ref, sizeof(ref));
	memcpy(ref, bi.ref, sizeof(uint64_t) * (bi.nref < kOSAsyncRef64Count ? bi.nref : kOSAsyncRef64Count));
	ref[kIOAsyncCalloutFuncIndex] = (io_user_reference_t)bi.cb;
	ref[kIOAsyncCalloutRefconIndex] = (io_user_reference_t)bi.refcon;
	io_user_reference_t a[5] = { fno, 1, bm.sid, bi.sid, two ? b2.sid : 0 };
	(void)isp_send_async(ref, a, two ? 5 : 4);
}

static void
isp_frame_tick(thread_call_param_t, thread_call_param_t)
{''')
sub('		b.gen = s_isp_gen;                      /* (mk_ispreturn.py) */', '		b.gen = s_isp_gen[ISP_TCH(b.pool)];     /* (mk_ispreturn.py) */')
sub('''static void
isp_stop_frames(void)
{
''', '''static void
isp_stop_frames(void)
{
	if (s_isp_lock != NULL) {               /* lavender (mk_isptele.py) */
		IOLockLock(s_isp_lock);
		s_isp_gen[1]++;
		IOLockUnlock(s_isp_lock);
	}
''')
sub('''		s_isp_gen++;
''', '''		s_isp_gen[0]++;
''')
sub('''static uint32_t
isp_return_all(void)
{''', '''static uint32_t
isp_return_all(uint32_t tch)                    /* lavender (mk_isptele.py): 1 the telephoto's */
{''')
sub('''	n = s_isp_nbuf;
	memcpy(back, s_isp_buf, sizeof(back[0]) * n);
	s_isp_nbuf = 0;
''', '''	n = 0;
	uint32_t keep = 0;
	for (uint32_t i = 0; i < s_isp_nbuf; i++) {
		if (ISP_TCH(s_isp_buf[i].pool) == tch) {
			back[n++] = s_isp_buf[i];
		} else {
			s_isp_buf[keep++] = s_isp_buf[i];
		}
	}
	s_isp_nbuf = keep;
''')
sub('		if (s_isp_buf[i].gen == s_isp_gen) {', '		if (s_isp_buf[i].gen == s_isp_gen[ISP_TCH(s_isp_buf[i].pool)]) {')
sub('isp_ms(), isp_return_all());', 'isp_ms(), isp_return_all(a0 == 1 ? 1 : 0));')
sub('	return ch < s_isp_ch && (ch == 0 || ch == 2);', '	return ch < s_isp_ch && (ch == 0 || ch == 2 || (ch == 1 && s_isp_tele));        /* (mk_isptele.py) */')
sub('	return ch == 0 ? sizeof(isp_back) / sizeof(isp_back[0]) :', '	return ch == 0 || (ch == 1 && s_isp_tele) ? sizeof(isp_back) / sizeof(isp_back[0]) :')
sub('	const struct isp_cfg *c = ch == 0 ? &isp_back[i] : &isp_front[i];', '	const struct isp_cfg *c = ch <= 1 ? &isp_back[i] : &isp_front[i];\n	const uint32_t tp = ch == 1 ? ISP_TP : 0;       /* lavender (mk_isptele.py) */')
for o, v in (('0x10', 1), ('0x54', 2), ('0x5c', 4), ('0x50', 5)):
    sub(f'	isp_put32(b, len, at + {o}, {v});', f'	isp_put32(b, len, at + {o}, tp + {v});')
sub('			isp_put32(buf, len, 0x20, a0 == 0 ? s_isp_sensor : 0x354);', '			isp_put32(buf, len, 0x20, a0 == 0 ? s_isp_sensor : a0 == 1 ? 0x353 : 0x354);')
sub('			isp_put32(buf, len, 0x64, 0);', '			isp_put32(buf, len, 0x64, a0 == 1 ? ISP_TP : 0);')
sub('			isp_put32(buf, len, 0xb4, 3);', '			isp_put32(buf, len, 0xb4, (a0 == 1 ? ISP_TP : 0) + 3);')
sub('			isp_put16(buf, len, 0x1a, a0 == 0 ? 0x0101 : 0);', '			isp_put16(buf, len, 0x1a, a0 <= 1 ? 0x0101 : 0);')
sub('a0 == 0 && afcap ? 1 : 0', 'a0 <= 1 && afcap ? 1 : 0')
sub('''		isp_put16(buf, len, 0xc, 0x400);
		what = "relative zoom factor 1.0";''', '''		isp_put16(buf, len, 0xc, (uint16_t)(a0 == 1 ? 0x800 : 0x400));  /* (mk_isptele.py) the telephoto: 2.0 */
		what = "relative zoom factor";''')
sub('''		s_isp_still_req++;
		what = "still capture: one still";''', '''		if (a0 == 1 && s_isp_run == 3) {        /* lavender (mk_isptele.py) */
			s_isp_still_req2++;
		} else {
			s_isp_still_req++;
		}
		what = "still capture: one still";''')
sub('	const uint32_t ch = s_isp_live_ch == 2 ? 2 : 0;', '	const uint32_t ch = s_isp_live_ch == 2 ? 2 : 0, tele = s_isp_meta_ch == 1 || s_isp_po != 0;     /* (mk_isptele.py) */')
sub('	uint32_t sel = s_isp_cfg_sel[ch];\n	const struct isp_cfg *c = ch == 0', '	uint32_t sel = s_isp_cfg_sel[tele && ch == 0 ? 1 : ch];\n	const struct isp_cfg *c = ch == 0')
sub('			isp_put32(b, len, 0x000, ch == 0 ? s_isp_sensor : 0x354);', '			isp_put32(b, len, 0x000, ch != 0 ? 0x354 : tele ? 0x353 : s_isp_sensor);')
sub('''	if (selector == 58 && s_isp_frames != 0 && s_isp_tc != NULL) {
''', '''	/* lavender (mk_isptele.py): the other of the back's two channels while one runs: the sensor streams already */
	if (selector == 58 && s_isp_run != 0 && s_isp_tele && args->scalarInputCount >= 1 && args->scalarInput[0] <= 1 &&
	    s_isp_live_ch == 0) {
		s_isp_run |= 1u << args->scalarInput[0];
		s_isp_still_req2 = 0;
		LOG("t=%u channel %llu started too", isp_ms(), (unsigned long long)args->scalarInput[0]);
		return kIOReturnSuccess;
	}
	if (selector == 59 && s_isp_run == 3 && args->scalarInputCount >= 1 && args->scalarInput[0] <= 1) {
		const uint32_t c = (uint32_t)args->scalarInput[0];
		s_isp_run &= ~(1u << c);
		IOLockLock(s_isp_lock);
		s_isp_gen[c]++;
		IOLockUnlock(s_isp_lock);
		LOG("t=%u channel %u stopped, the other goes on", isp_ms(), c);
		return kIOReturnSuccess;
	}
	if (selector == 58 && s_isp_frames != 0 && s_isp_tc != NULL) {
''')
sub('		s_isp_run = 1;\n', '		const bool tele = s_isp_tele && args->scalarInputCount >= 1 && args->scalarInput[0] == 1;       /* (mk_isptele.py) */\n		s_isp_still_req2 = 0;\n		s_isp_run = tele ? 2 : 1;\n')
sub('(s_isp_maxfps[s_isp_live_ch] + 128) >> 8', '(s_isp_maxfps[tele ? 1 : s_isp_live_ch] + 128) >> 8')
sub('''	PE_parse_boot_argn("lv_isp_log", &s_isp_log, sizeof(s_isp_log));
''', '''	PE_parse_boot_argn("lv_isp_log", &s_isp_log, sizeof(s_isp_log));
	PE_parse_boot_argn("lv_cam_tele", &s_isp_tele, sizeof(s_isp_tele));      /* (mk_isptele.py) */
''')
# the frame's channel (H10ISP looks the module up by it) and the pair's tag: H10ISPGraphFrameSyncNode holds a frame until the
# others with the same number are there: bit 31, how many (4 bits), the number (24 bits)
sub('''			isp_put16(b, len, 0x1ca, (uint16_t)ch);
''', '''			isp_put16(b, len, 0x1ca, (uint16_t)(tele && ch == 0 ? 1 : ch));         /* (mk_isptele.py) */
			/* the group's master: BWCrossoverNode lets only its frames through to the preview */
			if (s_isp_run == 3 && len > 0x153) {
				b[0x153] = (tele ? 1u : 0u) == s_isp_master;
			}
			if (s_isp_run == 3) {
				isp_put32(b, len, 0x1f8, 0x80000000u | s_sync_of << 24 | (s_sync_tag & 0xffffffu));
			}
''')
sub('''	struct isp_buf b2;
	bool two = go && isp_take_img(po + 4, &b2);
''', '''	struct isp_buf b2;
	s_sync_tag++;                           /* lavender (mk_isptele.py) */
	s_sync_of = s_isp_run == 3 && isp_has_pair(ISP_TP + 1, ISP_TP) ? 2 : 1;
	bool two = go && isp_take_img(po + 4, &b2);
''')
# a series on the telephoto while both run: Portrait's photo (0x247: the same command as 0x222 for a stream of a synchronized pair)
sub('''	case 0x222: {
''', '''	case 0x13a:             /* lavender (mk_isptele.py): H10ISPDevice::SetMaster */
		s_isp_master = a0 == 1;
		what = "the pair's master channel";
		break;
	case 0x247:             /* lavender (mk_isptele.py) */
	case 0x222: {
''')
sub('''			s_series.n = n + 1u;
''', '''			s_series_tele = (a0 & 0xffff) == 1 && s_isp_run == 3;   /* (mk_isptele.py) bit 31: of both channels */
			OSMemoryBarrier();
			s_series.n = n + 1u;
''')
sub('''	if (s_series.n != 0 && isp_has_pair(po + 2, po + 3)) {    /* (mk_isphdr.py) */
''', '''	if (s_series.n != 0 && s_series_tele && isp_has_pair(ISP_TP + 2, ISP_TP + 3)) { /* lavender (mk_isptele.py) */
		s_isp_po = ISP_TP;
		s_isp_crop2 = true;
		isp_series();
		s_isp_po = po;
		s_isp_crop2 = po != 0;
	}
	if (s_series.n != 0 && !s_series_tele && isp_has_pair(po + 2, po + 3)) {  /* (mk_isphdr.py) */
''')
# the series of a synchronized pair: H10ISP expects each of its frames of both channels, the two of a pair with one tag
sub('''		isp_still(&bi, &bm);
		s_series.i++;
''', '''		struct isp_buf wi, wm;          /* lavender (mk_isptele.py) */
		const bool pair = s_series_tele && s_isp_po != 0 && isp_take_pair(2, 3, &wi, &wm);
		s_sync_tag++;
		s_sync_of = pair ? 2 : 1;
		isp_still(&bi, &bm);
		if (pair) {
			s_isp_po = 0;
			s_isp_crop2 = false;
			isp_still(&wi, &wm);
			s_isp_po = ISP_TP;
			s_isp_crop2 = true;
		}
		s_series.i++;
''')
# the photo of 12 megapixels: the telephoto's is the middle half of it
sub('''		const uint32_t f[8] = { g[0], g[0], w, h, yp->bytesPerRow, cp->bytesPerRow, W, H };
		ok = isp_fit(p + x, p + at + x, va + yp->offset, va + cp->offset, f);
''', '''		const uint32_t z = s_isp_crop2 ? 1 : 0;         /* lavender (mk_isptele.py) */
		const uint32_t f[8] = { g[0], g[0], (w >> z) & ~1u, (h >> z) & ~1u, yp->bytesPerRow, cp->bytesPerRow, W, H };
		const uint32_t x1 = x + (z ? (w / 4) & ~1u : 0), y1 = z ? (h / 4) & ~1u : 0;
		ok = isp_fit(p + y1 * g[0] + x1, p + at + y1 / 2 * g[0] + x1, va + yp->offset, va + cp->offset, f);
''')
# each channel's own first calls in the buffers' log
sub('			if (s_isp_sess_sends < 3 && i < 2) {', '			if ((s_isp_sess_sends < 3 || (b.pool >= 4 && s_isp_sess_sends < 40)) && i < 1 + (s_isp_sess_sends < 3)) {      /* (mk_isptele.py) */')
# two channels, the depth maps and a series of both fill more than 64 places; a buffer without a place was lost
sub('#define ISP_NBUF 64\n', '#define ISP_NBUF 192      /* (mk_isptele.py) */\n')
sub('''			s_isp_buf[s_isp_nbuf++] = b;
		}
''', '''			s_isp_buf[s_isp_nbuf++] = b;
		} else {                                /* lavender (mk_isptele.py) */
			LOG("the queue is full: surface %u of pool %u is lost", b.sid, b.pool);
		}
''')
open(p, 'w', newline='\n').write(s)
print('mk_isptele: ok')
