r"""lavender: the frame metadata has the ISP's sections for sensor, output, AE, AF, AWB and colour (patch 1415).

H10ISP builds a frame's metadata dictionary from the sections of the metadata buffer, key by key for the keys
the capture stack asked for; a key whose section is absent is simply left out. Our buffer had the motion section
only, so a frame carried a handful of keys. CMCapture's motion attachments processor (Live Photo movie, video
stabilisation) needs CurrentFocusPosition of every frame (section 3), the stabiliser itself ExposureTime
(section 2) and the rolling shutter skew (section 0): without them every frame is dropped before the encoder.

The kernel writes the sections the ISP firmware writes for a plain preview frame now, from what its own camera
driver knows:
  0 sensor / frame   sensor ID, mode size and crops (the whole mode), zoom 1.0, frame rate, readout time, the
                     sensor constants (unity conversion gain, base ISO 100, black level 64), no OIS, no APS
  1 output           size of the delivered image, valid buffer rectangle (all of it)
  2 AE               exposure time (sensor lines -> microseconds), analog gain, the ISP's digital gain, mean luma
                     and target, stable flag, a lux estimate from exposure, gain and mean luma
  3 AF               a lens that stands still in focus, no face, no focus region, the lens position on H10ISP's
                     0..255 scale (lv_isp_focus, 128, until the autofocus driver gives the real one)
  4 AWB, 7 colour    the white balance gains the demosaic applies (1.0 = 0x1000), identity colour matrix, 5000 K
A zero-filled section is not neutral (H10ISP divides by several of the fields), so each one is filled or left out:
lv_isp_meta is the mask of the sections added (bit n = section n; default 0x9f, all six). The motion section
moves behind them. The still's metadata (mk_ispstill.py) is not touched here.

usage: python mk_ispmeta.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new, n=1):
    global s
    assert s.count(old) == n, (s.count(old), old[:60])
    s = s.replace(old, new)


sub('''static uint32_t s_isp_motion = 1, s_isp_gyro_hz = 100;
''', '''static uint32_t s_isp_motion = 1, s_isp_gyro_hz = 100;
/* lavender (mk_ispmeta.py): the sections of the frame metadata besides the motion one; lv_isp_meta is the mask of
 * the ones added (bit n = section n: 0 sensor, 1 output, 2 AE, 3 AF, 4 AWB, 7 colour) */
#define ISP_SEC_AT      0x200u
static uint32_t s_isp_meta = 0x9f, s_isp_focus = 128, s_isp_live_ch, s_isp_mean = 110;
static uint32_t isp_meta_fill(uint8_t *m, uint32_t size, uint32_t at, uint32_t wout, uint32_t hout, uint32_t *offs);
static void isp_put16(uint8_t *b, uint32_t len, uint32_t off, uint16_t v);
extern "C" void lv_cam_live_exp(uint32_t *lines, uint32_t *gain, uint32_t *vts);        /* bsd/dev/sweet_cam.c */
''')

sub('''/* the frame metadata: no section 0..20 (offset 0), section 21 = the samples since the last frame; returns the bytes */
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
''', '''/* the frame metadata: sections 0..4 and 7 (mk_ispmeta.py), section 21 = the samples since the last frame; the
 * others are absent (offset 0); returns the bytes */
static uint32_t
isp_motion_fill(uint8_t *m, uint32_t size, uint64_t now, uint32_t wout, uint32_t hout)
{
	uint32_t zero = 0, offs[8] = { 0, 0, 0, 0, 0, 0, 0, 0 };
	const uint32_t nsec = 22;
	/* lavender (mk_ispmeta.py) */
	const uint32_t at = isp_meta_fill(m, size, ISP_SEC_AT, wout, hout, offs);
	if (!s_isp_motion || size < at + 8) {
		uint32_t eight = 8;
		memcpy(m + 0x10, &eight, 4);
		memcpy(m + 0x14, offs, sizeof(offs));
		return at;
	}
	memcpy(m + 0x10, &nsec, 4);
	bzero(m + 0x14, 4 * nsec);
	memcpy(m + 0x14, offs, sizeof(offs));
	memcpy(m + 0x14 + 4 * 21, &at, 4);
''')

sub('''			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
''', '''			int mean = s_isp_frames == 2 ? isp_fill_camera(si) : -1;
			if (mean >= 0) {
				s_isp_mean = (uint32_t)mean;    /* (mk_ispmeta.py) the AE section's scene brightness */
			}
''')

sub('''			uint32_t mlen = isp_motion_fill(m, sm->allocSize, now);     /* (mk_ispmotion.py) */
''', '''			uint32_t mlen = isp_motion_fill(m, sm->allocSize, now, si != NULL ? si->width : 0,
			    si != NULL ? si->height : 0);       /* (mk_ispmotion.py, mk_ispmeta.py) */
''')

sub('''		s_isp_run = 1;
		if (s_isp_frames == 2) {
''', '''		s_isp_run = 1;
		s_isp_live_ch = args->scalarInputCount >= 1 && args->scalarInput[0] == 2 ? 2 : 0;       /* (mk_ispmeta.py) */
		if (s_isp_frames == 2) {
''')

sub('''/* a camera on the channel: 0 back, 2 front (1 telephoto and 3 infrared are not there) */
''', '''/*
 * lavender (mk_ispmeta.py): the metadata sections of a preview frame, from at on; offs[n] gets section n's place.
 * Returns the end. Fields not written are zero; what is written is what H10ISP needs to be nonzero (it divides
 * by several of them) and what the camera driver knows.
 */
static void
isp_rect16(uint8_t *b, uint32_t len, uint32_t off, uint32_t w, uint32_t h)
{
	isp_put16(b, len, off + 4, (uint16_t)w);
	isp_put16(b, len, off + 6, (uint16_t)h);
}

static uint32_t
isp_meta_fill(uint8_t *m, uint32_t size, uint32_t at, uint32_t wout, uint32_t hout, uint32_t *offs)
{
	static const uint32_t lens[8] = { 0x400, 0x1100, 0x1500, 0xe80, 0x100, 0, 0, 0x140 };
	const uint32_t ch = s_isp_live_ch == 2 ? 2 : 0;
	uint32_t sel = s_isp_cfg_sel[ch];
	const struct isp_cfg *c = ch == 0 ? &isp_back[sel < sizeof(isp_back) / sizeof(isp_back[0]) ? sel : 0] :
	    &isp_front[sel < sizeof(isp_front) / sizeof(isp_front[0]) ? sel : 0];
	const uint32_t W = c->w, H = c->h, fps = s_isp_fps ? s_isp_fps : 30;
	uint32_t lines = 1000, gain = 0x20, vts = 1516;
	lv_cam_live_exp(&lines, &gain, &vts);
	vts = vts ? vts : 1516;
	/* exposure: sensor lines of a frame of vts lines; analog gain 0x20 = 1x -> Q8.8; the ISP's digital gain is Q8.8 */
	const uint32_t frame_us = 1000000 / fps;
	uint32_t exp_us = (uint32_t)((uint64_t)lines * frame_us / vts), agc = gain * 8;
	const uint32_t dg = s_cam_dg < 256 ? 256 : s_cam_dg > 0xffff ? 0xffff : s_cam_dg;
	exp_us = exp_us ? exp_us : 1;
	agc = agc < 0x100 ? 0x100 : agc > 0xffff ? 0xffff : agc;
	const uint32_t mean = s_isp_mean ? s_isp_mean : 1;
	/* lux: about 8 / (seconds x gain) at the luma target of 110 (an f/1.8 lens at base ISO 100) */
	uint64_t lux = 8000000ull * 65536 / ((uint64_t)exp_us * agc * dg) * mean / 110;
	lux = lux < 1 ? 1 : lux > 100000 ? 100000 : lux;
	/* white balance: the demosaic's gains are 1/256, the sections' 1.0 is 0x1000 */
	const uint16_t wb[3] = { (uint16_t)(s_cam_wb_r * 16 > 0xffff ? 0xffff : s_cam_wb_r * 16), 0x1000,
		                 (uint16_t)(s_cam_wb_b * 16 > 0xffff ? 0xffff : s_cam_wb_b * 16) };
	wout = wout ? wout : W;
	hout = hout ? hout : H;
	for (uint32_t n = 0; n < 8; n++) {
		if (lens[n] == 0 || !(s_isp_meta & (1u << n)) || size < at + lens[n]) {
			continue;
		}
		uint8_t *b = m + at;
		const uint32_t len = lens[n];
		bzero(b, len);
		offs[n] = at;
		at += len;
		switch (n) {
		case 0:         /* sensor / frame */
			isp_put32(b, len, 0x000, ch == 0 ? s_isp_sensor : 0x354);
			/* readout time of the sensor (rolling shutter skew): the active lines of the frame */
			isp_put32(b, len, 0x014, (uint32_t)((uint64_t)frame_us * (vts > 16 ? vts - 16 : vts) / vts));
			isp_put32(b, len, 0x030, fps << 8);
			isp_rect16(b, len, 0x034, W, H);        /* raw crop */
			isp_rect16(b, len, 0x1fc, W, H);        /* sensor readout */
			isp_rect16(b, len, 0x28c, W, H);        /* total sensor crop */
			isp_rect16(b, len, 0x2a4, W, H);        /* the secondary scaler's */
			isp_put16(b, len, 0x2bc, (uint16_t)W);
			isp_put16(b, len, 0x2be, (uint16_t)H);
			isp_put16(b, len, 0x19a, (uint16_t)H);  /* rows ratios of the skew keys: 1 */
			isp_put16(b, len, 0x19e, (uint16_t)H);
			isp_put16(b, len, 0x1ba, (uint16_t)H);
			isp_put16(b, len, 0x1bc, 0x400);        /* zoom 1.0 (three taps) */
			isp_put16(b, len, 0x1be, 0x400);
			isp_put16(b, len, 0x2f2, 0x400);
			b[0x153] = 1;
			isp_put32(b, len, 0x15c, 0x10000);      /* conversion gain 1.0 */
			isp_put32(b, len, 0x160, 0x20000);      /* read noise at 1x, 8x */
			isp_put32(b, len, 0x164, 0x10000);
			isp_put32(b, len, 0x168, 100);          /* base ISO */
			isp_put32(b, len, 0x16c, 0x10000);
			isp_put32(b, len, 0x178, 64);           /* sensor black level (10 bit) */
			isp_put16(b, len, 0x184, 0x100);        /* digital gain range expansion 1.0 */
			isp_put32(b, len, 0x1ac, 4);            /* no OIS */
			isp_put16(b, len, 0x1ca, (uint16_t)ch);
			b[0x2ee] = 0xff;                        /* not a time machine frame */
			break;
		case 1:         /* output */
			isp_put16(b, len, 0x004, (uint16_t)wout);
			isp_put16(b, len, 0x006, (uint16_t)hout);
			isp_put32(b, len, 0x1034, wout);        /* valid buffer rectangle: x, y, w, h */
			isp_put32(b, len, 0x1038, hout);
			isp_put32(b, len, 0x1044, wout);        /* the secondary scaler's */
			isp_put32(b, len, 0x1048, hout);
			isp_put32(b, len, 0x10ac, 0xbf800000);  /* no HDR scene scores (-1.0f) */
			isp_put32(b, len, 0x10b0, 0xbf800000);
			break;
		case 2:         /* AE */
			isp_put32(b, len, 0x000, exp_us);
			isp_put16(b, len, 0x004, (uint16_t)agc);
			isp_put16(b, len, 0x008, 0x100);        /* no sensor digital gain */
			isp_put16(b, len, 0x00a, 1);            /* the AE block is valid */
			isp_put32(b, len, 0x010, mean > 95 && mean < 125 ? 1 : 0);      /* stable: inside our AE's dead band */
			isp_put32(b, len, 0x01c, mean);
			isp_put32(b, len, 0x020, 110);
			isp_put32(b, len, 0x024, (uint32_t)lux);
			isp_put16(b, len, 0x24c, 0x100);        /* exposure bias 0 */
			isp_put32(b, len, 0x6a4, 0x100);
			isp_put32(b, len, 0x1484, dg);
			break;
		case 3: {       /* AF: +0x18 stable, +0x1a and +0xd3e the lens position (CurrentFocusPosition is the second),
			 * +0x9c no face rectangle, +0xaa2 the statistics are new (state 0 at +0xaa8: focused), +0xd20 no focus
			 * region, +0xd3c the block is valid */
			const uint16_t focus = (uint16_t)(s_isp_focus > 255 ? 255 : s_isp_focus);
			isp_put16(b, len, 0x018, 1);
			isp_put16(b, len, 0x01a, focus);
			isp_put32(b, len, 0x09c, 0xffff);
			isp_put16(b, len, 0xaa2, 1);
			isp_put32(b, len, 0xd20, 0xffffffff);
			isp_put16(b, len, 0xd3c, 1);
			isp_put16(b, len, 0xd3e, focus);
			break;
		}
		case 4:         /* AWB: stable, colour temperature, the computed / grey world / current gains */
			isp_put16(b, len, 0x004, 1);
			isp_put32(b, len, 0x008, 5000);
			for (uint32_t i = 0; i < 3; i++) {
				isp_put16(b, len, 0x00c + 2 * i, wb[i]);
				isp_put16(b, len, 0x08c + 2 * i, wb[i]);
				isp_put16(b, len, 0x0ac + 2 * i, wb[i]);
			}
			break;
		case 7:         /* applied colour: gains, identity matrix (Q4.12), black level */
			for (uint32_t i = 0; i < 3; i++) {
				isp_put16(b, len, 0x058 + 2 * i, wb[i]);
				isp_put16(b, len, 0x074 + 2 * i, wb[i]);
				isp_put16(b, len, 0x05e + 8 * i, 0x1000);
			}
			b[0x82] = 1;
			isp_put16(b, len, 0x0a8, 64);
			break;
		default:
			break;
		}
	}
	return at;
}

/* a camera on the channel: 0 back, 2 front (1 telephoto and 3 infrared are not there) */
''')

sub('''	PE_parse_boot_argn("lv_isp_motion", &s_isp_motion, sizeof(s_isp_motion));        /* (mk_ispmotion.py) */
''', '''	PE_parse_boot_argn("lv_isp_motion", &s_isp_motion, sizeof(s_isp_motion));        /* (mk_ispmotion.py) */
	PE_parse_boot_argn("lv_isp_meta", &s_isp_meta, sizeof(s_isp_meta));              /* (mk_ispmeta.py) */
	PE_parse_boot_argn("lv_isp_focus", &s_isp_focus, sizeof(s_isp_focus));
''')
open(path, 'w', newline='\n').write(s)

# ---- bsd/dev/sweet_cam.c: what the AE set, for the metadata ----
path = f'{tree}/bsd/dev/sweet_cam.c'
s = open(path, newline='').read()
sub('''	cam_live_want_exp = lines;
	cam_live_want_gain = gain;
}
''', '''	cam_live_want_exp = lines;
	cam_live_want_gain = gain;
}

/* lavender (mk_ispmeta.py): the exposure (lines), analog gain (0x20 = 1x) and frame length (lines) in force, for
 * the AE section of the frame metadata */
void lv_cam_live_exp(uint32_t *lines, uint32_t *gain, uint32_t *vts);
void
lv_cam_live_exp(uint32_t *lines, uint32_t *gain, uint32_t *vts)
{
	*lines = cam_live_want_exp;
	*gain = cam_live_want_gain;
	*vts = cam_live_vts;
}
''')
open(path, 'w', newline='\n').write(s)
print('mk_ispmeta: ok')
