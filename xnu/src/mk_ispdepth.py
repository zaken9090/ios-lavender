"""lavender: the depth map of Portrait's preview (patch 1554).

On an iPhone the ISP matches the two back cameras itself and hands iOS a map beside every telephoto frame. iOS asks channel 1 for its
buffer pools (command 0x116): types 0xe horizontal shift, 0xf vertical, 0x10 statistics, 0x11 normalised shift. They are reported here
when the second camera gives the wide view (patch 1553), and a thread of our own does the matching:
- both views at 320x240 (the telephoto's field), each as its horizontal gradient, clipped: the two sensors' exposures do not matter;
- sums of absolute differences in windows of 9x9 for DEP_N shifts, the best one refined to 1/32 pixel (LavenderNeon.cpp);
- a pixel without a clear best shift takes the farther one of its neighbours; a quarter of the last map stays (less flicker).
The value is 1024 times 1/distance in 1/m; scale and offset are in the frame's metadata, section 44.
lv_cam_depth: 0 off; lv_cam_base (1/8 mm) as in patch 1552. lv_cam_dfake=1: a round foreground instead, to look at the renderer.

usage: python mk_ispdepth.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderNeon.cpp'
s = open(p, newline='').read()
s = s.rstrip('\n') + '''

/*
 * lavender (mk_ispdepth.py): the shift between two views. t, w: DEP_W x DEP_H bytes, the horizontal gradients (0..63); a point of t
 * at x is in w at x + d. out: d * 32, 0xffff where none is clearly the best. tmp: DEP_TMP bytes.
 */
#define DEP_W   320
#define DEP_H   240
#define DEP_N   40                      /* shifts -4 .. 35 */
#define DEP_LO  (-4)
#define DEP_R   4
#define DEP_TMP (DEP_W * (DEP_N * 2 + 2 * DEP_R + 16) * 2)
void lv_neon_match(const uint8_t *t, const uint8_t *w, uint16_t *out, uint16_t *tmp);
void
lv_neon_match(const uint8_t *t, const uint8_t *w, uint16_t *out, uint16_t *tmp)
{
	uint16_t *const col = tmp;                      /* per shift: the sums of the window's columns */
	uint16_t *const sum = tmp + DEP_W * DEP_N;      /* per shift: the windows of a row */
	uint8_t line[2][DEP_W + 64] __attribute__((aligned(16)));

	for (int i = 0; i < DEP_W * DEP_N; i++) {
		col[i] = 0;
	}
	for (int y = -DEP_R; y < DEP_H; y++) {
		/* the rows that come in and go out */
		for (int k = 0; k < 2; k++) {
			const int r = k == 0 ? y + DEP_R : y - DEP_R - 1;
			if (r < 0 || r >= DEP_H) {
				continue;
			}
			const uint8_t *a = t + r * DEP_W, *b = w + r * DEP_W;
			uint8_t *l = line[0];
			for (int x = 0; x < DEP_W + 64; x++) {  /* the wide row with its ends drawn out */
				const int q = x - 16;
				l[x] = b[q < 0 ? 0 : q >= DEP_W ? DEP_W - 1 : q];
			}
			for (int d = 0; d < DEP_N; d++) {
				const uint8_t *o = l + 16 + DEP_LO + d;
				uint16_t *c = col + d * DEP_W;
				for (int x = 0; x < DEP_W; x += 16) {
					const uint8x16_t v = vabdq_u8(vld1q_u8(a + x), vld1q_u8(o + x));
					uint16x8_t lo = vld1q_u16(c + x), hi = vld1q_u16(c + x + 8);
					lo = k == 0 ? vaddw_u8(lo, vget_low_u8(v)) : vsubw_u8(lo, vget_low_u8(v));
					hi = k == 0 ? vaddw_u8(hi, vget_high_u8(v)) : vsubw_u8(hi, vget_high_u8(v));
					vst1q_u16(c + x, lo);
					vst1q_u16(c + x + 8, hi);
				}
			}
		}
		if (y < 0) {
			continue;
		}
		for (int d = 0; d < DEP_N; d++) {
			const uint16_t *c = col + d * DEP_W;
			uint16_t *o = sum + d * DEP_W;
			uint32_t v = 0;
			for (int x = -DEP_R; x <= DEP_R; x++) {
				v += c[x < 0 ? 0 : x];
			}
			for (int x = 0; x < DEP_W; x++) {
				o[x] = (uint16_t)v;
				v += c[x + DEP_R + 1 < DEP_W ? x + DEP_R + 1 : DEP_W - 1];
				v -= c[x - DEP_R < 0 ? 0 : x - DEP_R];
			}
		}
		/* the best shift, and the best one that is not beside it */
		uint16_t *q = out + y * DEP_W;
		for (int x = 0; x < DEP_W; x += 8) {
			uint16x8_t m = vdupq_n_u16(0xffff), at = vdupq_n_u16(0), m2 = m;
			for (int d = 0; d < DEP_N; d++) {
				const uint16x8_t v = vld1q_u16(sum + d * DEP_W + x);
				const uint16x8_t less = vcltq_u16(v, m);
				at = vbslq_u16(less, vdupq_n_u16((uint16_t)d), at);
				m = vminq_u16(m, v);
			}
			for (int d = 0; d < DEP_N; d++) {
				const uint16x8_t v = vld1q_u16(sum + d * DEP_W + x);
				const uint16x8_t near = vcleq_u16(vabdq_u16(at, vdupq_n_u16((uint16_t)d)), vdupq_n_u16(1));
				m2 = vminq_u16(m2, vorrq_u16(v, near));
			}
			uint16_t a8[8], m8[8], s8[8];
			vst1q_u16(a8, at);
			vst1q_u16(m8, m);
			vst1q_u16(s8, m2);
			for (int i = 0; i < 8; i++) {
				const int d = a8[i];
				if (d == 0 || d == DEP_N - 1 || s8[i] < 160 || (uint32_t)m8[i] * 9 > (uint32_t)s8[i] * 8) {
					q[x + i] = 0xffff;
					continue;
				}
				const int l = sum[(d - 1) * DEP_W + x + i], r = sum[(d + 1) * DEP_W + x + i], z = l + r - 2 * (int)m8[i];
				const int f = z > 0 ? (l - r) * 16 / z : 0;
				const int o = (d + DEP_LO) * 32 + f;
				q[x + i] = (uint16_t)(o < 0 ? 0 : o);
			}
		}
	}
}
'''
open(p, 'w', newline='\n').write(s)

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:90])
    s = s.replace(a, b)


sub('''/* lavender (mk_isptele.py): the telephoto's frame beside''', '''/* ---- lavender (mk_ispdepth.py): the depth map */
extern void lv_neon_match(const uint8_t *t, const uint8_t *w, uint16_t *out, uint16_t *tmp);
#define DEP_W   320u
#define DEP_H   240u
#define DEP_SCRATCH     (256u << 10)
static struct {
	IOLock *lock;
	uint8_t *mem;                   /* two pictures, two gradients, the map, its last one, the matcher's */
	volatile uint32_t busy, maps;
	uint32_t us, valid, buffers;
} s_dep;
#define DEP_PIC(k)      (s_dep.mem + (k) * DEP_W * DEP_H)
#define DEP_GRAD(k)     (s_dep.mem + (2 + (k)) * DEP_W * DEP_H)
#define DEP_MAP(k)      ((uint16_t *)(void *)(s_dep.mem + (4 + 2 * (k)) * DEP_W * DEP_H))
#define DEP_TEMP        ((uint16_t *)(void *)(s_dep.mem + 8 * DEP_W * DEP_H))

/* the part w x h at p (bpr bytes a row) as DEP_W x DEP_H: the mean of what a pixel covers (at least one) */
static void
isp_dep_shrink(uint8_t *o, const uint8_t *p, uint32_t bpr, uint32_t w, uint32_t h)
{
	for (uint32_t y = 0; y < DEP_H; y++) {
		const uint32_t y0 = y * h / DEP_H, y1 = MAX((y + 1) * h / DEP_H, y0 + 1);
		for (uint32_t x = 0; x < DEP_W; x++) {
			const uint32_t x0 = x * w / DEP_W, x1 = MAX((x + 1) * w / DEP_W, x0 + 1);
			uint32_t v = 0;
			for (uint32_t j = y0; j < y1; j++) {
				for (uint32_t i = x0; i < x1; i++) {
					v += p[j * bpr + i];
				}
			}
			*o++ = (uint8_t)(v / ((y1 - y0) * (x1 - x0)));
		}
	}
}

static void
isp_dep_grad(uint8_t *o, const uint8_t *p)
{
	for (uint32_t y = 0; y < DEP_H; y++) {
		const uint8_t *a = p + (y > 0 ? y - 1 : 0) * DEP_W, *b = p + y * DEP_W, *c = p + (y + 1 < DEP_H ? y + 1 : y) * DEP_W;
		for (uint32_t x = 0; x < DEP_W; x++) {
			const uint32_t l = x > 0 ? x - 1 : 0, r = x + 1 < DEP_W ? x + 1 : x;
			const int v = (a[r] - a[l]) + 2 * (b[r] - b[l]) + (c[r] - c[l]);
			*o++ = (uint8_t)(v < -62 ? 1 : v > 62 ? 63 : v / 2 + 32);
		}
	}
}

static void
isp_dep_work(thread_call_param_t, thread_call_param_t)
{
	const uint64_t t0 = mach_absolute_time();
	static uint16_t *fresh;
	if (fresh == NULL) {
		fresh = (uint16_t *)IOMallocAligned(DEP_W * DEP_H * 2, 64);
	}
	if (fresh != NULL) {
		uint32_t base = 80, valid = 0;
		(void)PE_parse_boot_argn("lv_cam_base", &base, sizeof(base));
		isp_dep_grad(DEP_GRAD(0), DEP_PIC(0));
		isp_dep_grad(DEP_GRAD(1), DEP_PIC(1));
		lv_neon_match(DEP_GRAD(0), DEP_GRAD(1), fresh, DEP_TEMP);
		/* 1/32 pixel -> 1024/m: 1/Z = d / (f B), f 474 of these pixels, B base/8 mm */
		const uint32_t k = (uint32_t)(((1024ull * 8000) << 12) / (32 * 474 * (base != 0 ? base : 80)));
		IOLockLock(s_dep.lock);
		uint16_t *m = DEP_MAP(0);
		for (uint32_t y = 0; y < DEP_H; y++) {
			uint16_t *f = fresh + y * DEP_W, *o = m + y * DEP_W;
			/* holes: the farther of the nearest good ones to the left and to the right */
			uint32_t left = 0xffff;
			for (uint32_t x = 0; x < DEP_W; x++) {
				if (f[x] != 0xffff) {
					left = f[x];
					valid++;
					continue;
				}
				uint32_t e = x;
				while (e < DEP_W && f[e] == 0xffff) {
					e++;
				}
				const uint32_t right = e < DEP_W ? f[e] : 0xffff;
				const uint32_t v = left == 0xffff && right == 0xffff ? 0 : MIN(left, right);
				for (; x < e; x++) {
					f[x] = (uint16_t)(left == 0xffff && right == 0xffff && y > 0 ? f[(int32_t)x - (int32_t)DEP_W] : v);
				}
				x = e - 1;
			}
			for (uint32_t x = 0; x < DEP_W; x++) {
				const uint32_t v = MIN((f[x] * k) >> 12, 0x1ffeu);
				o[x] = (uint16_t)(s_dep.maps == 0 ? v : (o[x] + 3 * v) / 4);
			}
		}
		s_dep.maps++;
		s_dep.valid = valid * 100 / (DEP_W * DEP_H);
		IOLockUnlock(s_dep.lock);
	}
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	s_dep.us = (uint32_t)(ns / 1000);
	if (s_dep.maps % 150 == 1) {
		const uint16_t *m = DEP_MAP(0);
		LOG("t=%u depth map %u in %u us: %u %% matched; 1024/m at the middle %u, corners %u %u %u %u; %u buffers", isp_ms(), s_dep.maps,
		    s_dep.us, s_dep.valid, m[DEP_H / 2 * DEP_W + DEP_W / 2], m[20 * DEP_W + 20], m[20 * DEP_W + DEP_W - 20],
		    m[(DEP_H - 20) * DEP_W + 20], m[(DEP_H - 20) * DEP_W + DEP_W - 20], s_dep.buffers);
	}
	OSMemoryBarrier();
	s_dep.busy = 0;
}

/* both views of this tick, for the thread when it is free: main: the whole picture of the main camera */
static void
isp_dep_feed(SweetSurface *main)
{
	static thread_call_t tc;
	if (s_dep.lock == NULL || !s_dep_asked || s_dep.busy || main == NULL || s_duo_pic == NULL || s_duo_n == 0 || main->planeCount < 2) {
		return;
	}
	if (tc == NULL) {
		tc = thread_call_allocate_with_options(isp_dep_work, NULL, THREAD_CALL_PRIORITY_USER, THREAD_CALL_OPTIONS_ONCE);
	}
	const uint8_t *v = (const uint8_t *)main->kernelAddress();
	if (tc == NULL || v == NULL) {
		return;
	}
	const struct sweet_surface_plane *y = &main->planes[0];
	s_dep.busy = 1;
	isp_dep_shrink(DEP_PIC(0), v + y->offset + (uint64_t)(y->height / 4) * y->bytesPerRow + y->width / 4, y->bytesPerRow, y->width / 2,
	    y->height / 2);
	/* the middle half of the main's 541x406 in the second's picture */
	const uint32_t cw = 270, ch = 203;
	const int32_t x0 = ((int32_t)(DUO_W - cw) + (int32_t)s_duo_x - 512) / 2, y0 = ((int32_t)(DUO_H - ch) + (int32_t)s_duo_y - 512) / 2;
	isp_dep_shrink(DEP_PIC(1), s_duo_pic + (uint32_t)MIN(MAX(y0, 0), (int32_t)(DUO_H - ch)) * DUO_W +
	    (uint32_t)MIN(MAX(x0, 0), (int32_t)(DUO_W - cw)), DUO_W, cw, ch);
	thread_call_enter(tc);
}

/* a buffer of pool pi, whatever its format */
static bool
isp_take_any(uint32_t pi, struct isp_buf *bi)
{
	IOLockLock(s_isp_lock);
	bool go = false;
	for (uint32_t i = 0; i < s_isp_nbuf && !go; i++) {
		if (s_isp_buf[i].pool == pi) {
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

/* the map into a buffer of pool ISP_DP + k: 0 shift, 1 vertical shift, 2 statistics, 3 normalised */
#define ISP_DP  16u
static uint32_t
isp_dep_out(uint32_t k)
{
	static int fake = -1;
	struct isp_buf b;
	if (s_dep.lock == NULL || !isp_take_any(ISP_DP + k, &b)) {
		return 0;
	}
	if (fake < 0) {
		fake = 0;
		PE_parse_boot_argn("lv_cam_dfake", &fake, sizeof(fake));
	}
	SweetSurface *s = sweet_surface_copy(b.sid);
	uint8_t *v = s != NULL ? (uint8_t *)s->kernelAddress() : NULL;
	if (v != NULL) {
		const uint32_t W = s->width, H = s->height, bpr = s->planeCount != 0 ? s->planes[0].bytesPerRow : s->bytesPerRow;
		if (++s_dep.buffers <= 4) {
			LOG("t=%u depth buffer: pool %u surface %u %ux%u fmt %#x bpr %u size %llu", isp_ms(), b.pool, b.sid, W, H, s->pixelFormat,
			    bpr, (unsigned long long)s->allocSize);
		}
		if ((k == 0 || k == 3) && (uint64_t)bpr * H <= s->allocSize && bpr >= 2 * W) {
			IOLockLock(s_dep.lock);
			const uint16_t *m = DEP_MAP(0);
			const bool turn = H > W;        /* (asked for upright: AppleCVAPhoto turns it back clockwise) */
			for (uint32_t y = 0; y < H; y++) {
				uint16_t *o = (uint16_t *)(void *)(v + (uint64_t)y * bpr);
				for (uint32_t x = 0; x < W; x++) {
					const uint32_t mx = turn ? DEP_W - 1 - y * DEP_W / H : x * DEP_W / W, my = turn ? x * DEP_H / W : y * DEP_H / H;
					if (fake) {
						const int32_t ax = (int32_t)mx - 110, ay = (int32_t)my - 90;    /* (off the middle: a turn shows) */
						o[x] = ax * ax + ay * ay < 70 * 70 ? 1024 : 256;     /* (2048 on: no value to iOS) */
					} else {
						o[x] = m[my * DEP_W + mx];
					}
				}
			}
			IOLockUnlock(s_dep.lock);
		} else {
			bzero(v, s->allocSize);
		}
		sweet_dcache_flush((vm_offset_t)v, (unsigned)s->allocSize);
		sweet_surface_touch(s);
	}
	OSSafeReleaseNULL(s);
	return b.sid;
}

/* section 44 of the metadata: what the map's values mean: 1/m = offset + value * multiplier */
static uint32_t
isp_dep_meta(uint8_t *m, uint32_t size, uint32_t end)
{
	uint32_t n = 0;
	const uint32_t at = (end + 15) & ~15u, want = 45;
	/*
	 * The doubles 2^-40 and 1/1024. H10ISP puts its own pair (a table for the model's cameras) in place of these when
	 * either is zero, and then nearly the whole map was cut to "infinity": so the offset is next to nothing, not nothing.
	 */
	const uint64_t offset = (1023ull - 40) << 52, mult = (1023ull - 10) << 52;
	memcpy(&n, m + 0x10, 4);
	if (s_dep.lock == NULL || at + 0x200 > size || n > want || n < 1) {
		return end;
	}
	bzero(m + 0x14 + 4 * n, 4 * (want - n));
	bzero(m + at, 0x200);
	memcpy(m + at + 0x15c, &offset, 8);
	memcpy(m + at + 0x164, &mult, 8);
	memcpy(m + 0x14 + 4 * 44, &at, 4);
	memcpy(m + 0x10, &want, 4);
	return at + 0x200;
}

static void
isp_dep_init(void)
{
	uint32_t on = s_duo;
	PE_parse_boot_argn("lv_cam_depth", &on, sizeof(on));
	if (on == 0 || s_dep.lock != NULL) {
		return;
	}
	s_dep.mem = (uint8_t *)IOMallocAligned(8 * DEP_W * DEP_H + DEP_SCRATCH, 64);
	if (s_dep.mem != NULL) {
		bzero(s_dep.mem, 8 * DEP_W * DEP_H + DEP_SCRATCH);
		s_dep.lock = IOLockAlloc();
	}
}

/* lavender (mk_isptele.py): the telephoto's frame beside''')
# the wide picture of the main camera is still there when the telephoto's frame is made
sub('''	OSSafeReleaseNULL(sw);
	uint8_t *m = sm''', '''	isp_dep_feed(sw);               /* (mk_ispdepth.py) */
	OSSafeReleaseNULL(sw);
	uint8_t *m = sm''')
sub('''		s_isp_meta_ch = ~0u;
		sweet_dcache_flush((vm_offset_t)m, mlen);''', '''		s_isp_meta_ch = ~0u;
		mlen = isp_dep_meta(m, (uint32_t)sm->allocSize, mlen);  /* (mk_ispdepth.py) */
		sweet_dcache_flush((vm_offset_t)m, mlen);''')
sub('''	io_user_reference_t a[5] = { fno, 1, bm.sid, bi.sid, two ? b2.sid : 0 };
	(void)isp_send_async(ref, a, two ? 5 : 4);''', '''	io_user_reference_t a[9] = { fno, 1, bm.sid, bi.sid, two ? b2.sid : 0 };
	uint32_t na = two ? 5 : 4;
	for (uint32_t k = 0; k < 4; k++) {      /* (mk_ispdepth.py) */
		const uint32_t sid = isp_dep_out(k);
		if (sid != 0) {
			a[na++] = sid;
		}
	}
	(void)isp_send_async(ref, a, na);''')
sub('''	PE_parse_boot_argn("lv_cam_dx", &s_duo_x, sizeof(s_duo_x));
''', '''	isp_dep_init();                                                         /* (mk_ispdepth.py) */
	PE_parse_boot_argn("lv_cam_dx", &s_duo_x, sizeof(s_duo_x));
''')
sub('''	case 0x7002: {''', '''	case 0x116:             /* lavender (mk_ispdepth.py): the telephoto's depth pools: u16 type, u16 number, 16 bytes each */
		if (a0 == 1 && isp_present(1) && s_dep.lock != NULL) {
			s_dep_asked = 1;
			static const uint16_t type[4] = { 0xe, 0xf, 0x10, 0x11 };
			isp_put32(buf, len, 0xc, 4);
			for (uint32_t i = 0; i < 4; i++) {
				isp_put16(buf, len, 0x10 + 16 * i, type[i]);
				isp_put16(buf, len, 0x12 + 16 * i, (uint16_t)(ISP_DP + i));
			}
			what = "buffer pools: depth";
		}
		break;
	case 0x7002: {''')
open(p, 'w', newline='\n').write(s)
print('mk_ispdepth: ok')
