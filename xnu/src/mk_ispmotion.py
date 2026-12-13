r"""lavender: ISP motion data (patch 1410).

On the iPhone the ISP firmware stamps every frame with the gyro samples of its exposure: the frame metadata
section 21 ("Motion meta-data") holds {u16 version, u16 count, 4 bytes} and count samples of 100 bytes:
+0x00 ISP time, +0x08 motion time (u64, host clock), +0x10 u16 type, +0x16 u16 convergence, +0x18 attitude
quaternion W X Y Z (int32, 2^-30), +0x28 rotation rate X Y Z (int32 rad/s, 2^-16), +0x34 predicted attitude
(W X Y Z, 2^-30), +0x44 acceleration X Y Z (int32 g, 2^-16). H10ISP.mediacapture turns them into
kFigCaptureStreamMetadata_ISPMotionData (version 0, count, 0x28 bytes each: motion time, convergence, quaternion,
rate), which BWMotionAttachmentsNode needs before it lets a frame through to video stabilisation and the movie
encoder: without them a Live Photo movie had no video at all.

Here the emulated ISP asks the sensor hub (SMGR, TopazAudio.cpp) for the gyro and the accelerometer while the
camera streams (lv_isp_gyro_hz, default 100 = SMGR's cap; the HID services' own wish is kept: the higher wins),
integrates the attitude from the rotation rate (fixed point, Q30) and puts the samples that came since the last
frame into each frame's metadata. Axes: the device frame iOS's HID gyro gets (x right, y up, z out of the screen).
lv_isp_motion=0 leaves the section out.

usage: python mk_ispmotion.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, old[:80], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


# ---- TopazAudio.cpp: the ISP's wish next to the HID services' ----
patch('iokit/Kernel/arm/TopazAudio.cpp', [
    ('''extern "C" void
lv_sns_want(unsigned kind, uint32_t hz)
{
	if (kind < SNS_KINDS && sns_want_hz[kind] != hz) {
		sns_want_hz[kind] = hz;
		sns_dirty = true;                       /* picked up by qrtr_poll (the only glink sender thread) */
	}
}''', '''/* lavender (mk_ispmotion.py): the HID services' and the ISP's wishes, the higher one is asked for */
static volatile uint32_t sns_hid_hz[SNS_KINDS], sns_isp_hz[SNS_KINDS];

static void
sns_merge(unsigned kind)
{
	uint32_t hz = sns_hid_hz[kind] > sns_isp_hz[kind] ? sns_hid_hz[kind] : sns_isp_hz[kind];
	if (sns_want_hz[kind] != hz) {
		sns_want_hz[kind] = hz;
		sns_dirty = true;                       /* picked up by qrtr_poll (the only glink sender thread) */
	}
}

extern "C" void
lv_sns_want(unsigned kind, uint32_t hz)
{
	if (kind < SNS_KINDS) {
		sns_hid_hz[kind] = hz;
		sns_merge(kind);
	}
}

extern "C" void
lv_sns_isp_want(unsigned kind, uint32_t hz)
{
	if (kind < SNS_KINDS) {
		sns_isp_hz[kind] = hz;
		sns_merge(kind);
	}
}'''),
])

# ---- SweetHID.cpp: gyro / accelerometer samples to the ISP as well ----
patch('iokit/Kernel/arm/hid/SweetHID.cpp', [
    ('''extern "C" volatile int lv_sns_fake[4];''',
     '''extern "C" void lv_isp_motion(unsigned kind, int32_t x, int32_t y, int32_t z, uint64_t ts);  /* LavenderIsp.cpp (mk_ispmotion.py) */
extern "C" volatile int lv_sns_fake[4];'''),
    ('''	/* lavender (mk_snsfake.py): DIAG lv:snsfake, a value + 1 (0 = the real reading) */''',
     '''	if (kind == LVS_ACCEL || kind == LVS_GYRO) {
		lv_isp_motion(kind, x, y, z, ts);       /* lavender (mk_ispmotion.py): the ISP's frame motion data */
	}
	/* lavender (mk_snsfake.py): DIAG lv:snsfake, a value + 1 (0 = the real reading) */'''),
])

# ---- LavenderIsp.cpp: the samples, the attitude, the metadata section ----
patch('iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''static uint32_t s_isp_fno;
static uint32_t s_isp_sent;
''', '''static uint32_t s_isp_fno;
static uint32_t s_isp_sent;

/*
 * lavender (mk_ispmotion.py): motion data like the ISP firmware's (frame metadata section 21).
 * Samples come from the sensor hub on the TopazAudio thread (SweetHID.cpp lv_sns_sample, device frame, Q16).
 */
extern "C" void lv_sns_isp_want(unsigned kind, uint32_t hz);   /* TopazAudio.cpp */
static uint32_t s_isp_motion = 1, s_isp_gyro_hz = 100;
struct isp_mot {
	uint64_t ts;
	int32_t q[4];           /* attitude W X Y Z, Q30 */
	int32_t g[3];           /* rad/s, Q16 */
	int32_t a[3];           /* g, Q16 */
};
#define ISP_NMOT 256
static struct isp_mot s_mot[ISP_NMOT];
static volatile uint32_t s_mot_head;    /* samples written (index = head % ISP_NMOT) */
static int64_t s_mot_q[4] = { 1ll << 30, 0, 0, 0 };
static int32_t s_mot_a[3];
static uint64_t s_mot_last_ts, s_mot_sent_ts;
static uint32_t s_mot_frames, s_mot_samples;
static IOSimpleLock *s_mot_lock;

extern "C" void
lv_isp_motion(unsigned kind, int32_t x, int32_t y, int32_t z, uint64_t ts)
{
	if (!s_isp_motion || !s_isp_run || s_mot_lock == NULL) {
		return;
	}
	if (kind == 0) {        /* accelerometer: m/s2 (+g face up) -> g as iOS's (-1 face up) */
		s_mot_a[0] = (int32_t)(-(int64_t)x * 10000 / 98067);
		s_mot_a[1] = (int32_t)(-(int64_t)y * 10000 / 98067);
		s_mot_a[2] = (int32_t)(-(int64_t)z * 10000 / 98067);
		return;
	}
	/* gyro: q += q (x) (0, w dt / 2), then one Newton step back to unit length */
	uint64_t dns = 0;
	if (s_mot_last_ts != 0 && ts > s_mot_last_ts) {
		absolutetime_to_nanoseconds(ts - s_mot_last_ts, &dns);
		if (dns > 100000000ull) {
			dns = 0;        /* a gap (camera restarted): no rotation from it */
		}
	}
	s_mot_last_ts = ts;
	int64_t h[3] = { (int64_t)x * (int64_t)dns / 2000000000ll << 14, (int64_t)y * (int64_t)dns / 2000000000ll << 14,
		         (int64_t)z * (int64_t)dns / 2000000000ll << 14 };       /* half angles, Q30 */
	int64_t *q = s_mot_q;
	int64_t w = q[0] - ((q[1] * h[0] + q[2] * h[1] + q[3] * h[2]) >> 30);
	int64_t qx = q[1] + ((q[0] * h[0] + q[2] * h[2] - q[3] * h[1]) >> 30);
	int64_t qy = q[2] + ((q[0] * h[1] - q[1] * h[2] + q[3] * h[0]) >> 30);
	int64_t qz = q[3] + ((q[0] * h[2] + q[1] * h[1] - q[2] * h[0]) >> 30);
	int64_t n2 = (w * w + qx * qx + qy * qy + qz * qz) >> 30;
	int64_t f = ((3ll << 30) - n2) / 2;
	q[0] = (w * f) >> 30;
	q[1] = (qx * f) >> 30;
	q[2] = (qy * f) >> 30;
	q[3] = (qz * f) >> 30;
	IOSimpleLockLock(s_mot_lock);
	struct isp_mot *m = &s_mot[s_mot_head % ISP_NMOT];
	m->ts = ts;
	for (int i = 0; i < 4; i++) {
		m->q[i] = (int32_t)q[i];
	}
	m->g[0] = x;
	m->g[1] = y;
	m->g[2] = z;
	memcpy(m->a, s_mot_a, sizeof(m->a));
	s_mot_head++;
	IOSimpleLockUnlock(s_mot_lock);
}

/* the frame metadata: no section 0..20 (offset 0), section 21 = the samples since the last frame; returns the bytes */
static uint32_t
isp_motion_fill(uint8_t *m, uint32_t size, uint64_t now)
{
	uint32_t zero = 0;
	if (!s_isp_motion || size < 0x208) {
		uint32_t one = 1;
		memcpy(m + 0x10, &one, 4);
		memcpy(m + 0x14, &zero, 4);
		return 64;
	}
	const uint32_t at = 0x200, nsec = 22;
	memcpy(m + 0x10, &nsec, 4);
	bzero(m + 0x14, 4 * nsec);
	memcpy(m + 0x14 + 4 * 21, &at, 4);
	uint32_t cap = (size - at - 8) / 100, n = 0;
	uint8_t *s = m + at + 8;
	IOSimpleLockLock(s_mot_lock);
	uint32_t head = s_mot_head, first = head > ISP_NMOT ? head - ISP_NMOT : 0;
	for (uint32_t i = first; i < head && n < cap; i++) {
		const struct isp_mot *p = &s_mot[i % ISP_NMOT];
		if (p->ts <= s_mot_sent_ts || p->ts > now) {
			continue;
		}
		uint8_t *e = s + 100 * n;
		bzero(e, 100);
		/* +0 ISP time: the host clock (sel 13). +8 the motion coprocessor's time, microseconds: H10ISP turns it
		 * into host time with CoreMotion's sideband time sync, which says here that the coprocessor's clock is
		 * the host clock in microseconds (userland LVMetal.m lv_sideband_install) */
		uint64_t ns = 0, us;
		absolutetime_to_nanoseconds(p->ts, &ns);
		us = ns / 1000;
		memcpy(e + 0x00, &p->ts, 8);
		memcpy(e + 0x08, &us, 8);
		uint16_t type = 1, conv = 1;
		memcpy(e + 0x10, &type, 2);
		memcpy(e + 0x16, &conv, 2);
		memcpy(e + 0x18, p->q, 16);
		memcpy(e + 0x28, p->g, 12);
		memcpy(e + 0x34, p->q, 16);     /* predicted attitude: the same (no look-ahead) */
		memcpy(e + 0x44, p->a, 12);
		s_mot_sent_ts = p->ts;
		n++;
	}
	IOSimpleLockUnlock(s_mot_lock);
	uint16_t hdr[2] = { 1, (uint16_t)n };
	memcpy(m + at, hdr, 4);
	memcpy(m + at + 4, &zero, 4);
	s_mot_samples += n;
	if (++s_mot_frames <= 3 || s_mot_frames % 300 == 0) {
		LOG("t=%u motion: frame %u, %u samples (%u in all, cap %u, metadata %u bytes)", isp_ms(), s_mot_frames, n,
		    s_mot_samples, cap, size);
	}
	return at + 8 + 100 * n;
}
'''),
    ('''		if (m != NULL) {
			memcpy(m + 4, &now, 8);
			memcpy(m + 0xc, &fno, 4);
			uint32_t one = 1, zero = 0;
			memcpy(m + 0x10, &one, 4);
			memcpy(m + 0x14, &zero, 4);
			sweet_dcache_flush((vm_offset_t)m, 64);
			sweet_surface_touch(sm);
		}''', '''		if (m != NULL) {
			memcpy(m + 4, &now, 8);
			memcpy(m + 0xc, &fno, 4);
			uint32_t mlen = isp_motion_fill(m, sm->allocSize, now);     /* (mk_ispmotion.py) */
			sweet_dcache_flush((vm_offset_t)m, mlen);
			sweet_surface_touch(sm);
		}'''),
    ('''	if (s_isp_run && s_isp_frames == 2) {
		lv_cam_live_stop();
	}
	s_isp_run = 0;''', '''	if (s_isp_run && s_isp_frames == 2) {
		lv_cam_live_stop();
	}
	if (s_isp_run && s_isp_motion) {
		lv_sns_isp_want(1, 0);                  /* (mk_ispmotion.py) */
		lv_sns_isp_want(0, 0);
	}
	s_isp_run = 0;'''),
    ('''	if (selector == 58 && s_isp_frames != 0 && s_isp_tc != NULL) {
		s_isp_run = 1;''', '''	if (selector == 58 && s_isp_frames != 0 && s_isp_tc != NULL) {
		if (s_isp_motion) {
			if (s_mot_lock == NULL) {
				s_mot_lock = IOSimpleLockAlloc();
			}
			s_mot_sent_ts = mach_absolute_time();   /* (mk_ispmotion.py) only samples of this run */
			lv_sns_isp_want(1, s_isp_gyro_hz);
			lv_sns_isp_want(0, s_isp_gyro_hz);
		}
		s_isp_run = 1;'''),
    ('''	PE_parse_boot_argn("lv_isp_stamp", &s_isp_stamp, sizeof(s_isp_stamp));''',
     '''	PE_parse_boot_argn("lv_isp_stamp", &s_isp_stamp, sizeof(s_isp_stamp));
	PE_parse_boot_argn("lv_isp_motion", &s_isp_motion, sizeof(s_isp_motion));        /* (mk_ispmotion.py) */
	PE_parse_boot_argn("lv_isp_gyro_hz", &s_isp_gyro_hz, sizeof(s_isp_gyro_hz));'''),
])
print('mk_ispmotion: ok')
