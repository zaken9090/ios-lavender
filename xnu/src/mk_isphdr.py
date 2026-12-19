"""lavender: the HDR photo: a series of frames at different exposures.

In a scene with much contrast the Camera app asks H10ISP for an exposure bracket: command 0x222 has the number of frames (+0xc)
and each one's exposure against the metered one (+0xe, 16 bits each, 1/256 stops). iOS has queued one buffer more than
that: a frame at the metered exposure goes first ("prebracket"). We did not know the command: every buffer waited its second
for a capture command and went out as a single still, all alike, and the photo was never saved.

Now the series is taken in one go, at 12 megapixels when mk_shot12.py can, else from the preview's frames with the sensor's
exposure changed, and each frame carries its place: the AE section's +0xc bracketed, +0xd number, +0xe last, +0xf prebracket,
+0x6b4 exposure. The CPP leaves these frames alone: iOS merges them, which lowers the noise too.

boot-arg: lv_isp_hdr=0: the command is not answered, as before.

usage: python mk_isphdr.py XNU_TREE (after mk_shot12.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


I = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'

patch(I, '''extern "C" void lv_cam_shot_done(void);
static struct {''', '''extern "C" void lv_cam_shot_done(void);
/* lavender (mk_isphdr.py): a series asked for: n frames, the first at the metered exposure; i, on: while it is taken */
extern "C" void lv_cam_live_bias(int32_t ev);
#define ISP_SERIES      9
static struct {
	volatile uint32_t n;
	int32_t ev[ISP_SERIES];
	uint32_t i, of;
	bool on, full;                  /* being taken; from the 12 megapixel frames */
} s_series;
static struct {''')
patch(I, '''		if (a >= 16 && b >= 16) {
			const uint64_t g =''', '''		if (a >= 16 && b >= 16 && !s_series.on) {
			const uint64_t g =''')
patch(I, '''		    still || (shot && lv_cam_cpp_enabled()) ? nonr''', '''		    still || (shot && lv_cam_cpp_enabled() && !s_series.on) ? nonr''')
patch(I, '''	if (!shot && an != 0 && asumY != 0) {''', '''	const bool learn = !shot && !s_series.on;
	if (learn && an != 0 && asumY != 0) {''')
patch(I, '''	if (!shot && gn != 0) {''', '''	if (learn && gn != 0) {''')
patch(I, '''	if (!shot && s_cam_awb && awn >= 256) {''', '''	if (learn && s_cam_awb && awn >= 256) {''')
patch(I, '''	if (shot) {                             /* (mk_shot12.py) */''', '''	if (shot && !s_series.on) {             /* (mk_shot12.py) */''')
patch(I, '''		if (s_isp_frames == 2) {
			static const int32_t even = 0;''', '''		if (s_isp_frames == 2 && s_series.on) {         /* (mk_isphdr.py) */
			const bool first = s_series.i == 0;
			if (first || s_series.full) {
				isp_shot_take(w, h, first ? s_series.of : 0, s_series.ev);
				s_series.full = s_shot.raw != NULL;
			}
			if (!s_series.full) {
				lv_cam_live_bias(s_series.ev[s_series.i]);
			}
		} else if (s_isp_frames == 2) {
			static const int32_t even = 0;''')
patch(I, '''			s_shot.raw = NULL;
			lv_cam_shot_done();
		}
		s_shot_last''', '''			s_shot.raw = NULL;
			if (!s_series.on || s_series.i + 1 == s_series.of) {
				lv_cam_shot_done();
			}
		}
		s_shot_last''')
patch(I, '''		m[sec2 + 0xf] = 0;                      /* pre-bracketing */
''', '''		m[sec2 + 0xf] = 0;                      /* pre-bracketing */
		if (s_series.on) {                      /* (mk_isphdr.py) the frame's place in the series */
			const uint32_t i = s_series.i;
			const int16_t ev = (int16_t)s_series.ev[i];
			m[sec2 + 0xc] = i != 0;
			m[sec2 + 0xd] = (uint8_t)i;
			m[sec2 + 0xe] = i + 1 == s_series.of;
			m[sec2 + 0xf] = i == 0;
			if (offs[0] != 0) {
				uint32_t us = 0;
				memcpy(m + sec2 + 0x6b4, &ev, 2);
				memcpy(&us, m + sec2, 4);       /* the exposure time with it */
				us = ev < 0 ? us >> (-ev >> 8) : us << (ev >> 8);
				us = us != 0 ? us : 1;
				memcpy(m + sec2, &us, 4);
			}
		}
''')
patch(I, '''/* lavender (mk_ispwait.py): lv_isp_wait =''', '''/* lavender (mk_isphdr.py): the series, all its frames now */
static bool isp_take_pair(uint32_t pi, uint32_t pm, struct isp_buf *bi, struct isp_buf *bm);
static void
isp_series(void)
{
	struct isp_buf bi, bm;
	const uint64_t t0 = mach_absolute_time();
	s_series.of = s_series.n;
	s_series.n = 0;
	s_series.i = 0;
	s_series.full = false;
	s_series.on = true;
	while (s_series.i < s_series.of && isp_take_pair(2, 3, &bi, &bm)) {
		isp_still(&bi, &bm);
		s_series.i++;
	}
	if (s_series.i < s_series.of) {
		lv_cam_shot_done();
	}
	s_series.on = false;
	lv_cam_live_bias(0);
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
	LOG("t=%u series: %u of %u frames%s in %llu ms", isp_ms(), s_series.i, s_series.of, s_series.full ? " of 12 megapixels" : "",
	    ns / 1000000);
}

/* lavender (mk_ispwait.py): lv_isp_wait =''')
patch(I, '''	bool still = s_isp_still_wait == 0 || s_isp_still_req != 0;
''', '''	if (s_series.n != 0 && isp_has_pair(2, 3)) {    /* (mk_isphdr.py) */
		s_isp_still_since = 0;
		isp_series();
	}
	bool still = s_isp_still_wait == 0 || s_isp_still_req != 0;
''')
patch(I, '''	case 0x12a:
		/* lavender (mk_isptlcap.py)''', '''	case 0x222: {
		/* lavender (mk_isphdr.py): an exposure bracket */
		static int hdr = -1;
		uint16_t n = 0;
		if (hdr < 0) {
			hdr = 1;
			PE_parse_boot_argn("lv_isp_hdr", &hdr, sizeof(hdr));
		}
		if (len >= 0x10) {
			memcpy(&n, buf + 0xc, 2);
		}
		if (hdr != 0 && n != 0 && n < ISP_SERIES && len >= 0xeu + 2u * n) {
			s_series.ev[0] = 0;
			for (uint32_t i = 0; i < n; i++) {
				int16_t ev;
				memcpy(&ev, buf + 0xe + 2 * i, 2);
				s_series.ev[i + 1] = ev;
			}
			LOG("t=%u series of %u: %d %d %d %d (1/256 stops)", isp_ms(), n, s_series.ev[1], n > 1 ? s_series.ev[2] : 0,
			    n > 2 ? s_series.ev[3] : 0, n > 3 ? s_series.ev[4] : 0);
			OSMemoryBarrier();
			s_series.n = n + 1u;
			what = "a series of stills";
		}
		break;
	}
	case 0x12a:
		/* lavender (mk_isptlcap.py)''')
print("ok")
