r"""lavender: autofocus of the main camera - the DW9800 lens actuator and a contrast AF in the ISP (patch 1421).

The stills were soft: nothing drove the lens actuator (CCI bus 1, 7-bit address 0x0c), so the lens sat where the
spring holds it (infinity) and every near subject was out of focus; the ISP reported a fixed focus position.

Actuator (bsd/dev/sweet_cam.c): its parameters come from the vendor partition at run time, as the sensor's tables
do (libactuator_lavender_s5kgm1_<module>_dw9800.so; nothing of it in this repository): the I2C address, the DAC
width, the register a position goes to (MSB there, LSB in the next one, as msm_actuator's byte-wide DAC write) and
the power-up sequence. The camera thread - the only one on the CCI bus - powers the actuator up after the sensor's
tables, moves the lens when the ISP asks for another code (lv_cam_live_af) and parks it in steps before it powers
the actuator down at stop (no click).

Contrast AF (iokit/Kernel/arm/LavenderIsp.cpp): the conversion of each preview frame adds up the horizontal
luma differences in the middle third of the picture (sharpness: pixel pairs against the pairs before, squared,
above a noise floor, per sample and scaled by the mean luma so the AE does not move it). Scans start only once the
exposure has settled. A scan steps the lens over lv_af_lo..lv_af_hi by lv_af_step, lv_af_settle frames per position,
stops early once the sharpness has fallen well below its peak, then scans +-lv_af_step around the best code in
steps of a quarter of it and stays at the sharpest. Continuous AF (lv_af=1, default) scans at the start and
again when the scene changes: sharpness below 60 % of the locked value or the mean luma 25 away from it for 8
frames. The AF metadata section reports the lens code (0..255 scale) and "stable" only when no scan runs.
lv_af=0: no AF, the lens at lv_af_code. Front camera: fixed focus, no actuator.

Lines: "LV CAM: actuator ...", "LV ISP: AF scan (reason) ...", "LV ISP: AF locked at code N ...".

usage: python mk_af.py XNU_TREE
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


patch('bsd/dev/sweet_cam.c', [
('''static volatile uint32_t cam_live_want_exp = 1000, cam_live_want_gain = 0x40, cam_live_vts = 1516;
''', '''static volatile uint32_t cam_live_want_exp = 1000, cam_live_want_gain = 0x40, cam_live_vts = 1516;

/*
 * lavender (mk_af.py): the main camera's lens actuator (DW9800), its parameters from the vendor library at run time:
 * 7-bit address, DAC bits, the position register (MSB; LSB in the next one) and the power-up writes.
 */
static struct {
	unsigned addr, bits, reg, ninit;
	uint16_t init[16][2];
	uint32_t initdelay[16];
	bool ok;
} cam_act;
static volatile uint32_t cam_live_want_af = 0xffffffffu, cam_live_af = 0xffffffffu;

static bool
cam_act_load(void)
{
	static const char *names[] = { "libactuator_lavender_s5kgm1_ofilm_i_dw9800.so",
		                       "libactuator_lavender_s5kgm1_sunny_ii_dw9800.so",
		                       "libactuator_lavender_s5kgm1_ofilm_iii_dw9800.so" };
	uint8_t *lib = NULL;
	uint64_t size = 0;
	const uint8_t *d = NULL;
	uint32_t dsize = 0;

	if (cam_act.ok) {
		return true;
	}
	for (unsigned i = 0; lib == NULL && i < 3; i++) {
		lib = ce_file(names[i], &size);
	}
	if (lib == NULL || size < 0x34 || le32(lib) != 0x464c457f || lib[4] != 1) {
		printf("LV CAM: actuator: no DW9800 library in the vendor partition's /lib\\n");
		goto out;
	}
	{
		uint32_t shoff = le32(lib + 0x20), shent = le16(lib + 0x2e), shnum = le16(lib + 0x30), shstr = le16(lib + 0x32);
		if (shent < 40 || shstr >= shnum || (uint64_t)shoff + (uint64_t)shent * shnum > size) {
			goto bad;
		}
		uint32_t stroff = le32(lib + shoff + shent * shstr + 0x10);
		for (uint32_t i = 0; i < shnum && d == NULL; i++) {
			const uint8_t *sh = lib + shoff + shent * i;
			uint32_t nm = stroff + le32(sh), off = le32(sh + 0x10), sz = le32(sh + 0x14);
			if ((uint64_t)nm + 6 <= size && memcmp(lib + nm, ".data", 6) == 0 && (uint64_t)off + sz <= size) {
				d = lib + off;
				dsize = sz;
			}
		}
	}
	/* actuator params: name +0x4a, I2C address (8-bit) +0x90, DAC bits +0xa4, register table (size +0xa8, the
	 * first entry's write type +0xac, register +0xb4), power-up writes (count +0x16c, 24 bytes each from +0x170:
	 * register +0, value +8, delay +20) */
	if (d == NULL || dsize < 0x300 || strnstr((const char *)d + 0x4a, "dw9800", 40) == NULL || le32(d + 0x90) == 0 ||
	    le32(d + 0x90) > 0xfe || le16(d + 0xa4) < 8 || le16(d + 0xa4) > 12 || le32(d + 0xa8) < 1 || le32(d + 0xac) != 1 ||
	    le32(d + 0x16c) == 0 || le32(d + 0x16c) > 16) {
		goto bad;
	}
	cam_act.addr = le32(d + 0x90) >> 1;
	cam_act.bits = le16(d + 0xa4);
	cam_act.reg = le16(d + 0xb4);
	cam_act.ninit = le32(d + 0x16c);
	for (unsigned i = 0; i < cam_act.ninit; i++) {
		const uint8_t *e = d + 0x170 + 24 * i;
		cam_act.init[i][0] = le16(e);
		cam_act.init[i][1] = le16(e + 8);
		cam_act.initdelay[i] = le32(e + 20);
	}
	cam_act.ok = true;
	printf("LV CAM: actuator: %.40s: address 0x%02x, %u-bit codes to register 0x%02x, %u power-up writes\\n", d + 0x4a,
	    cam_act.addr, cam_act.bits, cam_act.reg, cam_act.ninit);
	goto out;
bad:
	printf("LV CAM: actuator: the library's layout is not the one known\\n");
out:
	if (lib != NULL) {
		kfree_data(lib, (vm_size_t)size);
	}
	return cam_act.ok;
}

static int
cam_act_move(uint32_t code)
{
	uint8_t b[3] = { (uint8_t)cam_act.reg, (uint8_t)(code >> 8), (uint8_t)code };   /* MSB, then LSB (next register) */
	int r = cci_write(1, cam_act.addr, b, 3);
	if (r == 0) {
		cam_live_af = code;
	}
	return r;
}

/* power-up writes, then the lens to the code asked for (or the middle) */
static void
cam_act_on(void)
{
	int bad = 0;
	if (cam_front || !cam_act_load()) {
		return;
	}
	for (unsigned i = 0; i < cam_act.ninit; i++) {
		uint8_t b[2] = { (uint8_t)cam_act.init[i][0], (uint8_t)cam_act.init[i][1] };
		bad |= cci_write(1, cam_act.addr, b, 2);
		delay(cam_act.initdelay[i] > 1000 ? (int)cam_act.initdelay[i] : 1000);   /* (the chip wants ~1 ms after power-up) */
	}
	uint32_t code = cam_live_want_af != 0xffffffffu ? cam_live_want_af : 1u << (cam_act.bits - 1);
	bad |= cam_act_move(code);
	printf("LV CAM: actuator: on, lens at code %u (errors 0x%x)\\n", code, bad);
}

/* the lens back towards its rest in steps (no click), then the actuator's power-down (the first power-up write) */
static void
cam_act_off(void)
{
	if (cam_front || !cam_act.ok || cam_live_af == 0xffffffffu) {
		return;
	}
	for (uint32_t c = cam_live_af; c > 64;) {
		c = c > 128 ? c - 64 : 64;
		(void)cam_act_move(c);
		IOSleep(4);
	}
	(void)cam_act_move(0);
	IOSleep(4);
	uint8_t b[2] = { (uint8_t)cam_act.init[0][0], (uint8_t)cam_act.init[0][1] };
	(void)cci_write(1, cam_act.addr, b, 2);
	cam_live_af = 0xffffffffu;
	printf("LV CAM: actuator: parked and off\\n");
}
'''),
('''	if (!cam_rdi_on()) {
		printf("LV CAM: live: no RDI path\\n");
		return;
	}
	wr(cr_vfe, 0x0c4, 0xffffffffu);         /* every frame of the 32 (lv:camraw wrote one: 1 frame/s) */''',
'''	cam_act_on();                           /* lavender (mk_af.py) */
	if (!cam_rdi_on()) {
		printf("LV CAM: live: no RDI path\\n");
		cam_act_off();
		return;
	}
	wr(cr_vfe, 0x0c4, 0xffffffffu);         /* every frame of the 32 (lv:camraw wrote one: 1 frame/s) */'''),
('''			werr |= cam_live_expose(exp, gain);
			nset++;
		}''', '''			werr |= cam_live_expose(exp, gain);
			nset++;
		}
		/* lavender (mk_af.py): the lens to the code the ISP's AF asks for */
		uint32_t af = cam_live_want_af;
		if (cam_act.ok && !cam_front && af != 0xffffffffu && af != cam_live_af) {
			werr |= cam_act_move(af) << 8;
		}'''),
('''	cam_live_up = 0;
	(void)cam_write_table(&cam_stop, "stop");''', '''	cam_live_up = 0;
	cam_act_off();                          /* lavender (mk_af.py) */
	(void)cam_write_table(&cam_stop, "stop");'''),
('''/* lavender (mk_ispmeta.py): the exposure (lines), analog gain (0x20 = 1x) and frame length (lines) in force, for''',
'''/* lavender (mk_af.py): the lens code the AF wants (the camera thread moves the lens); the code in force and the
 * DAC's bits, 0 when there is no actuator (front camera, no library) */
void lv_cam_live_af(uint32_t code);
void
lv_cam_live_af(uint32_t code)
{
	uint32_t max = cam_act.ok ? (1u << cam_act.bits) - 1 : 1023;
	cam_live_want_af = code > max ? max : code;
}

unsigned lv_cam_live_af_info(uint32_t *code);
unsigned
lv_cam_live_af_info(uint32_t *code)
{
	*code = cam_live_af;
	return cam_act.ok && !cam_front && cam_live_up ? cam_act.bits : 0;
}

/* lavender (mk_ispmeta.py): the exposure (lines), analog gain (0x20 = 1x) and frame length (lines) in force, for'''),
])

patch('iokit/Kernel/arm/LavenderIsp.cpp', [
('''extern "C" void lv_cam_live_ae(uint32_t mean);
''', '''extern "C" void lv_cam_live_ae(uint32_t mean);
extern "C" void lv_cam_live_af(uint32_t code);                  /* (mk_af.py) */
extern "C" unsigned lv_cam_live_af_info(uint32_t *code);

/*
 * lavender (mk_af.py): contrast autofocus. s_af_sharp: the last preview frame's sharpness (horizontal luma differences
 * in the middle third, per sample, scaled to mean luma 128).
 */
static uint32_t s_af = 1, s_af_lo = 64, s_af_hi = 960, s_af_step = 64, s_af_settle = 2, s_af_code = 300;
static uint32_t s_af_sharp, s_af_front;
static struct {
	int phase;                      /* 0 idle (locked), 1 coarse scan, 2 fine scan */
	uint32_t code, wait, best, bestv, lo, hi, step, falls, positions, lockv, lockmean, drift, fno, still, lastmean;
	uint64_t t0;
} s_afs;

static void
isp_af_scan(const char *why, uint32_t mean)
{
	s_afs.phase = 1;
	s_afs.lo = s_af_lo;
	s_afs.hi = s_af_hi;
	s_afs.step = s_af_step ? s_af_step : 64;
	s_afs.code = s_afs.lo;
	s_afs.wait = s_af_settle + 1;
	s_afs.best = s_afs.lo;
	s_afs.bestv = 0;
	s_afs.falls = 0;
	s_afs.positions = 0;
	s_afs.t0 = mach_absolute_time();
	lv_cam_live_af(s_afs.code);
	LOG("AF scan (%s): codes %u..%u step %u, mean luma %u", why, s_afs.lo, s_afs.hi, s_afs.step, mean);
}

/* one preview frame: the scan's next step, or the watch for a changed scene */
static void
isp_af_frame(uint32_t mean)
{
	uint32_t code = 0;
	unsigned bits = lv_cam_live_af_info(&code);
	if (s_af == 0 || s_af_front || bits == 0) {
		return;
	}
	uint32_t v = s_af_sharp;
	/* scans start only on a settled exposure: the mean within 4 of the last frame's for 6 frames */
	int dl = (int)mean - (int)s_afs.lastmean;
	s_afs.still = dl > -4 && dl < 4 ? s_afs.still + 1 : 0;
	s_afs.lastmean = mean;
	if (s_afs.phase == 0 && s_afs.still < 6) {
		return;
	}
	if (s_afs.phase == 0) {
		if (s_afs.lockv == 0) {
			isp_af_scan("start", mean);
			return;
		}
		int dm = (int)mean - (int)s_afs.lockmean;
		bool changed = v * 10 < s_afs.lockv * 6 || dm > 25 || dm < -25;
		s_afs.drift = changed ? s_afs.drift + 1 : 0;
		if (s_afs.drift >= 8) {
			s_afs.drift = 0;
			isp_af_scan(v * 10 < s_afs.lockv * 6 ? "sharpness fell" : "brightness changed", mean);
		}
		return;
	}
	if (code != s_afs.code) {
		return;                         /* (the lens is not there yet) */
	}
	if (s_afs.wait > 0 && --s_afs.wait > 0) {
		return;
	}
	s_afs.positions++;
	if (v > s_afs.bestv) {
		s_afs.bestv = v;
		s_afs.best = s_afs.code;
		s_afs.falls = 0;
	} else if (v * 10 < s_afs.bestv * 7) {
		s_afs.falls++;
	}
	if (s_af_log_n++ < s_af_log) {
		LOG("AF %s code %u: sharpness %u (best %u at %u)", s_afs.phase == 1 ? "coarse" : "fine", s_afs.code, v, s_afs.bestv,
		    s_afs.best);
	}
	uint32_t next = s_afs.code + s_afs.step;
	if (next > s_afs.hi || next > (1u << bits) - 1 || s_afs.falls >= 3) {
		if (s_afs.phase == 1 && s_afs.step >= 8) {
			/* around the best in a quarter of the step */
			s_afs.phase = 2;
			uint32_t st = s_afs.step;
			s_afs.lo = s_afs.best > st ? s_afs.best - st : 0;
			s_afs.hi = s_afs.best + st;
			s_afs.step = st / 4;
			s_afs.falls = 0;
			s_afs.bestv = 0;
			next = s_afs.lo;
		} else {
			s_afs.phase = 0;
			s_afs.lockv = s_afs.bestv;
			s_afs.lockmean = mean;
			s_afs.drift = 0;
			lv_cam_live_af(s_afs.best);
			uint64_t ns = 0;
			absolutetime_to_nanoseconds(mach_absolute_time() - s_afs.t0, &ns);
			LOG("AF locked at code %u (sharpness %u, %u positions, %llu ms)", s_afs.best, s_afs.bestv, s_afs.positions,
			    ns / 1000000);
			return;
		}
	}
	s_afs.code = next;
	s_afs.wait = s_af_settle + 1;
	lv_cam_live_af(next);
}
'''),
('''static uint32_t s_isp_meta = 0x9f, s_isp_focus = 128, s_isp_live_ch, s_isp_mean = 110;''',
 '''static uint32_t s_isp_meta = 0x9f, s_isp_focus = 128, s_isp_live_ch, s_isp_mean = 110;
static uint32_t s_af_log = 60, s_af_log_n;                       /* (mk_af.py) lv_af_log: AF step lines */'''),
# sharpness in the conversion loop: accumulate over the middle third
('''	/* Bayer: main GRBG (G R / B G), front BGGR (B G / G R) */
	uint64_t ysum = 0;''', '''	/* Bayer: main GRBG (G R / B G), front BGGR (B G / G R) */
	uint64_t ysum = 0;
	uint64_t asum = 0, asumY = 0, an = 0;           /* (mk_af.py) sharpness of the middle third */
	s_af_front = front;'''),
('''		memcpy(yout, yrow, W);
		if (cout != NULL) {
			memcpy(cout, crow, W);
		}
	}''', '''		memcpy(yout, yrow, W);
		if (cout != NULL) {
			memcpy(cout, crow, W);
		}
		if (y >= H / 3 && y < 2 * H / 3 && (y & 1) == 0) {
			for (uint32_t x = W / 3; x < 2 * W / 3; x++) {
				/* pairs against the pair before (less noise), squared (edges over grain), a noise floor */
				int d = (int)yrow[x] + (int)yrow[x + 1] - (int)yrow[x - 2] - (int)yrow[x - 3];
				d = d < 0 ? -d : d;
				asum += d > 6 ? (uint32_t)(d * d) : 0;
				asumY += yrow[x];
			}
			an += W / 3;
		}
	}
	if (an != 0 && asumY != 0) {
		uint64_t my = asumY / an + 1;           /* per sample, at mean luma 128 */
		s_af_sharp = (uint32_t)MIN(asum * 16384 / (my * my) / an * 64, 0xffffffffull);
	}'''),
('''			if (mean < 0) {
				isp_fill_pattern(si, fno);      /* (no camera frame yet: the pattern) */
			} else if (fno % 4 == 0) {''', '''			if (mean >= 0) {
				isp_af_frame((uint32_t)mean);   /* (mk_af.py) */
			}
			if (mean < 0) {
				isp_fill_pattern(si, fno);      /* (no camera frame yet: the pattern) */
			} else if (fno % 4 == 0) {'''),
('''			const uint16_t focus = (uint16_t)(s_isp_focus > 255 ? 255 : s_isp_focus);
			isp_put16(b, len, 0x018, 1);''', '''			uint16_t focus = (uint16_t)(s_isp_focus > 255 ? 255 : s_isp_focus);
			/* (mk_af.py) the lens code in force on a 0..255 scale; stable while no scan runs */
			uint32_t code = 0;
			unsigned bits = lv_cam_live_af_info(&code);
			if (bits != 0 && code != 0xffffffffu) {
				focus = (uint16_t)(code >> (bits - 8));
			}
			isp_put16(b, len, 0x018, bits != 0 && s_afs.phase != 0 ? 0 : 1);'''),
('''	PE_parse_boot_argn("lv_isp_focus", &s_isp_focus, sizeof(s_isp_focus));''', '''	PE_parse_boot_argn("lv_isp_focus", &s_isp_focus, sizeof(s_isp_focus));
	PE_parse_boot_argn("lv_af", &s_af, sizeof(s_af));                /* (mk_af.py) */
	PE_parse_boot_argn("lv_af_lo", &s_af_lo, sizeof(s_af_lo));
	PE_parse_boot_argn("lv_af_hi", &s_af_hi, sizeof(s_af_hi));
	PE_parse_boot_argn("lv_af_step", &s_af_step, sizeof(s_af_step));
	PE_parse_boot_argn("lv_af_settle", &s_af_settle, sizeof(s_af_settle));
	PE_parse_boot_argn("lv_af_code", &s_af_code, sizeof(s_af_code));
	PE_parse_boot_argn("lv_af_log", &s_af_log, sizeof(s_af_log));
	if (s_af == 0) {
		lv_cam_live_af(s_af_code);
	}'''),
])
print('ok')
