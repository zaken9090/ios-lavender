"""lavender: the camera frame conversion with tables (patch 1402).

isp_fill_camera (mk_camlive.py) turned each Bayer cell into an output pixel with, per colour, a 64-bit multiply
(black level, digital gain x white balance), a clamp and a gamma lookup: ~70 ms a 1504x1128 frame, ~14 preview frames
a second. The three steps are one function of the 10-bit raw value per colour; three 1024-entry tables, rebuilt
when the gains change (the AE moves the digital gain), do them with one load each.

Measured, the conversion was bound by memory, not by that arithmetic: ~23 ms of a frame went to copying raw lines out
of the Normal non-cacheable RDI buffer and most of the rest to byte stores into the write-combined pool surface. The raw
buffer is now read through a cacheable view of it (invalidated once a frame) and each output row is built in cached
memory and copied out whole. The frame tick keeps a fixed cadence (it was armed a period after each conversion). A frame carries the host time it is ready at, not the time its conversion began (lv_isp_stamp=0); the ISP clock rate given to mediaserverd is the rate of that host clock (it said 24 MHz).

usage: python mk_ispfast.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	uint64_t ysum = 0;
	int64_t gg = (int64_t)s_cam_dg << 8, gr = (int64_t)s_cam_dg * s_cam_wb_r, gb = (int64_t)s_cam_dg * s_cam_wb_b;''',
    '''	uint64_t ysum = 0;
	int64_t gg = (int64_t)s_cam_dg << 8, gr = (int64_t)s_cam_dg * s_cam_wb_r, gb = (int64_t)s_cam_dg * s_cam_wb_b;
	/* lavender (mk_ispfast.py): black level, gain and gamma of a 10-bit value per colour, one table each */
	static uint8_t lut[3][1024];
	static int64_t lutFor[3] = { -1, -1, -1 };
	const int64_t gains[3] = { gr, gg, gb };
	for (uint32_t c = 0; c < 3; c++) {
		if (lutFor[c] != gains[c]) {
			for (int v = 0; v < 1024; v++) {
				int o = (int)(((v - 64) * gains[c]) >> 18);
				lut[c][v] = s_cam_gamma[o < 0 ? 0 : o > 255 ? 255 : o];
			}
			lutFor[c] = gains[c];
		}
	}
	const uint8_t *lr = lut[0], *lg = lut[1], *lb = lut[2];''')
sub('''			R = (int)(((R - 64) * gr) >> 18);         /* 10 bits, black 64, digital gain x white balance -> 8 bits */
			G = (int)(((G - 64) * gg) >> 18);
			B = (int)(((B - 64) * gb) >> 18);
			R = s_cam_gamma[R < 0 ? 0 : R > 255 ? 255 : R];
			G = s_cam_gamma[G < 0 ? 0 : G > 255 ? 255 : G];
			B = s_cam_gamma[B < 0 ? 0 : B > 255 ? 255 : B];''',
    '''			R = lr[R];                                 /* 10 bits, black 64, digital gain x white balance, gamma */
			G = lg[G];
			B = lb[B];''')

# the raw frame through a cacheable view (invalidated once a frame), the output rows built in cached memory
sub('''extern "C" void lv_cam_live_ae(uint32_t mean);''', '''extern "C" void lv_cam_live_ae(uint32_t mean);
extern "C" uint64_t lv_cam_live_pa(void);       /* (mk_ispfast.py) the raw buffer's physical address */''')
sub('''	uint64_t t0 = mach_absolute_time();
	if (s_cam_gamma[255] == 0) {''', '''	uint64_t t0 = mach_absolute_time();
	/*
	 * lavender (mk_ispfast.py): the RDI buffer is Normal non-cacheable: the line copies took ~23 ms a frame. A cacheable
	 * view of it (a descriptor of its own, mapped once), invalidated before each frame, reads at cache speed.
	 */
	static const uint8_t *cview;
	static uint64_t cviewPa;
	uint64_t rpa = lv_cam_live_pa();
	if (rpa != 0 && cviewPa != rpa) {
		IOMemoryDescriptor *md = IOMemoryDescriptor::withAddressRange(rpa, 4u << 20,
		    kIODirectionInOut | (kIOCopybackCache << kIOMemoryBufferCacheShift), TASK_NULL);
		IOMemoryMap *map = md != NULL ? md->map(kIOMapCopybackCache) : NULL;
		if (map != NULL) {
			cview = (const uint8_t *)map->getVirtualAddress();        /* (kept for good, with md) */
			cviewPa = rpa;
			LOG("the raw buffer %#llx: a cacheable view for the conversion", rpa);
		} else {
			OSSafeReleaseNULL(md);
		}
	}
	if (cview != NULL && cviewPa == rpa && (uint64_t)rs * rh <= (4u << 20)) {
		sweet_dcache_flush((vm_offset_t)cview, (unsigned)((uint64_t)rs * rh));
		raw = cview;
	}
	if (s_cam_gamma[255] == 0) {''')
sub('''		uint8_t *yo = va + yp->offset + (uint64_t)y * yp->bytesPerRow;
		uint8_t *co = (y & 1) ? NULL : va + cp->offset + (uint64_t)(y / 2) * cp->bytesPerRow;''',
    '''		/* (mk_ispfast.py) the row in cached memory, then one copy out: byte stores to the pool surface were ~40 ms a frame */
		static uint8_t yrow[4096], crow[4096];
		uint8_t *yout = va + yp->offset + (uint64_t)y * yp->bytesPerRow;
		uint8_t *cout = (y & 1) ? NULL : va + cp->offset + (uint64_t)(y / 2) * cp->bytesPerRow;
		uint8_t *yo = yrow, *co = cout != NULL ? crow : NULL;''')
sub('''				co[x] = (uint8_t)(cb < 0 ? 0 : cb > 255 ? 255 : cb);
				co[x + 1] = (uint8_t)(cr < 0 ? 0 : cr > 255 ? 255 : cr);
			}
		}''', '''				co[x] = (uint8_t)(cb < 0 ? 0 : cb > 255 ? 255 : cb);
				co[x + 1] = (uint8_t)(cr < 0 ? 0 : cr > 255 ? 255 : cr);
			}
		}
		memcpy(yout, yrow, W);
		if (cout != NULL) {
			memcpy(cout, crow, W);
		}''')

# the frame tick on a fixed cadence: armed after a ~40 ms conversion, a 33 ms delay made a ~75 ms period (13 fps)
sub('''	uint64_t dl;
	clock_interval_to_deadline(1000 / (s_isp_fps ? s_isp_fps : 30), kMillisecondScale, &dl);
	thread_call_enter_delayed(s_isp_tc, dl);''', '''	/* lavender (mk_ispfast.py): one period after the previous tick, not after this one's work; late: at once */
	static uint64_t next;
	uint64_t now = mach_absolute_time(), period = 0;
	nanoseconds_to_absolutetime(1000000000ull / (s_isp_fps ? s_isp_fps : 30), &period);
	next = (next != 0 && next + 2 * period > now && next < now + period) ? next + period : now;
	if (next <= now) {
		next = now + 1;
	}
	thread_call_enter_delayed(s_isp_tc, next);''')

# the frame's host time: taken before a ~45 ms conversion, the frame came to mediaserverd already old
sub('''		SweetSurface *si = sweet_surface_copy(bi.sid), *sm = sweet_surface_copy(bm.sid);
		if (si != NULL) {
			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;''', '''		SweetSurface *si = sweet_surface_copy(bi.sid), *sm = sweet_surface_copy(bm.sid);
		if (si != NULL) {
			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
			if (s_isp_stamp) {
				now = mach_absolute_time();    /* lavender (mk_ispfast.py): the time the frame is ready */
			}''')
sub('''static uint32_t s_isp_fps = 30;''', '''static uint32_t s_isp_fps = 30;
static uint32_t s_isp_stamp = 1;        /* lavender (mk_ispfast.py): lv_isp_stamp=0 stamps frames before the conversion */
static uint32_t s_isp_back;             /* buffers mediaserverd gave back */''')
sub('''	PE_parse_boot_argn("lv_isp_log", &s_isp_log, sizeof(s_isp_log));''', '''	PE_parse_boot_argn("lv_isp_log", &s_isp_log, sizeof(s_isp_log));
	PE_parse_boot_argn("lv_isp_stamp", &s_isp_stamp, sizeof(s_isp_stamp));''')
sub('''		IOLockLock(s_isp_lock);
		if (s_isp_nbuf < ISP_NBUF) {
			s_isp_buf[s_isp_nbuf++] = b;
		}''', '''		IOLockLock(s_isp_lock);
		s_isp_back++;
		if (s_isp_nbuf < ISP_NBUF) {
			s_isp_buf[s_isp_nbuf++] = b;
		}''')
sub('''			LOG("t=%u frame %u: image %u (pool %u) metadata %u -> %#x", isp_ms(), fno, bi.sid, bi.pool, bm.sid, r);''', '''			LOG("t=%u frame %u: image %u (pool %u) metadata %u -> %#x; buffers given back %u, waiting %u", isp_ms(), fno, bi.sid,
			    bi.pool, bm.sid, r, s_isp_back, s_isp_nbuf);''')

# the ISP clock rate: frames are stamped with mach_absolute_time, which here ticks at 19.2 MHz, not 24
sub('''		isp_put32(buf, len, 8, 24000000);''', '''		{
			/* lavender (mk_ispfast.py): the rate of the clock the frames are stamped with (19.2 MHz here) */
			mach_timebase_info_data_t tb;
			clock_timebase_info(&tb);
			isp_put32(buf, len, 8, tb.numer ? (uint32_t)(1000000000ull * tb.denom / tb.numer) : 24000000);
		}''')
sub('''		what = "config: 24 MHz timestamps, channels";''', '''		what = "config: timestamp clock rate, channels";''')

path2 = f'{tree}/bsd/dev/sweet_cam.c'
t = open(path2, newline='').read()
old = '''int
lv_cam_live_frame(const uint8_t **raw, uint32_t *w, uint32_t *h, uint32_t *stride, uint32_t *seq, uint32_t *front)'''
assert t.count(old) == 1
t = t.replace(old, '''/* lavender (mk_ispfast.py): the raw buffer's physical address (LavenderIsp maps it cacheable) */
uint64_t lv_cam_live_pa(void);
uint64_t
lv_cam_live_pa(void)
{
	return cam_live_up && cr_buf != 0 ? cr_buf_pa : 0;
}

''' + old)
open(path2, 'w', newline='').write(t)

open(path, 'w', newline='').write(s)
print('mk_ispfast: ok')
