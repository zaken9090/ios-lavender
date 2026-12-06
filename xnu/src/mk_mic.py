"""lavender: microphone capture, step by step (patch 1274, AUDIO-PLAN A6).

Recipe from the lavender kernel (MiCode lavender-q-oss: sound/soc/codecs/sdm660_cdc/msm-analog-cdc.c,
msm-digital-cdc.c, sound/soc/msm/sdm660-internal.c, qdsp6v2 q6afe/q6adm/q6asm). Path:
  PM660L analog codec (SPMI slave 3: 0xF000 its digital part, 0xF100 its analog part) ADC1 (AMIC1, handset mic)
  and ADC2 (AMIC3, second mic) -> PDM over the LPI pins -> SDM660 digital codec (0x152C0000) DEC1/DEC2 ->
  AFE port INT3_MI2S_TX (0x1035) -> ADM LIVE_REC COPP -> ASM OPEN_READ_V3 (session 2) -> our buffers.

boot-arg lv_mic (default 0 = nothing), bits, each step logged before it runs ("LVMIC: ..."):
  1  who owns the SPMI channels of slave 3 peripherals 0xF0 / 0xF1 (arbiter tables only)
  2  read the codec's peripheral type/subtype/revision (0xF004/5, 0xF104/5, 0xF100+0x00..0x03)
  4  the whole capture at boot, as soon as the ADSP core is READY: 1 s quiet, then the A4 tone on the speaker
     (audio_secs / audio_level / audio_freq as for A4; quiet and short please: audio_secs=1 audio_level=1500),
     then 0.5 s; every 0.5 s a line per mic with its RMS and its level at 1 kHz (Goertzel over each 20 ms
     buffer). A working mic: the 1 kHz level jumps while the tone plays.
lv_mic_gain: ADC gain field (TX_n_EN bits 6:3), default 8. lv_mic_sd: AFE channel mode (1 SD0 default, 2 SD1, 5 QUAD01);
lv_mic_stereo: 1 (default) or 0. lv_mic_ch: the mic iOS records (0 bottom ADC1, 1 top ADC3; default: iOS's data source).
For iOS (mk_codecin.py, device "Codec"): lv_mic_running() asks the audio thread for the same capture (mic_start /
mic_stop from mic_poll, a level line "LVMIC iOS" every 5 s), lv_mic_pull() takes frames from a 200 ms mono FIFO.
PM660L L7 (mic bias supply) is never switched: it is the USB PHY's vdda33 as well.

usage: python mk_mic.py XNU_TREE
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazAudio.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


# READ_DONE in the APR receive path
sub('''	if (h->opcode == 0x00010D99u) {                 /* ASM_DATA_EVENT_WRITE_DONE_V2 */''',
    '''	if (h->opcode == 0x00010D9Au) {                 /* ASM_DATA_EVENT_READ_DONE_V2 (lavender: mk_mic.py) */
		extern void lv_mic_read_done(const uint32_t *p, uint32_t n);
		lv_mic_read_done(p, n);
		return;
	}
	if (h->opcode == 0x00010D99u) {                 /* ASM_DATA_EVENT_WRITE_DONE_V2 */''')

MIC = r'''
/* ---- lavender (mk_mic.py): microphone capture, boot-arg lv_mic (AUDIO-PLAN A6) */
extern "C" int lv_pmic_byte(int write, unsigned addr, uint8_t *val);
extern "C" void lv_pmic_owners(unsigned peripheral);

#define MIC_BUF_N       4
#define MIC_BUF_BYTES   3840                            /* 20 ms: 960 frames, 2 ch s16 */
#define MIC_PORT        0x1035                          /* INT3_MI2S_TX */
#define MIC_ASM         0x0201                          /* ASM session 2, stream 1 */
static uint64_t mic_pa;
static uint8_t *mic_va;
static uint32_t mic_handle, mic_reads, mic_bad;
static volatile bool mic_on;
static volatile uint8_t *mic_dc;                        /* SDM660 digital codec */
/* per channel, over the current half second: sum of squares, 1 kHz power, buffers */
static uint64_t mic_sq[2], mic_g[2];
static uint32_t mic_nb;
static int16_t mic_first[8];
static bool mic_first_set;
/* what is up, for mic_stop(); the mono stream iOS records from (device "Codec", mk_codecin.py) */
static bool mic_mclk, mic_bclk, mic_portup, mic_mapped, mic_asm_open, mic_adm_open, mic_live;
static uint16_t mic_copp = 0xFFFF;
static uint32_t mic_gain = 8, mic_ch;                   /* lv_mic_gain; mic_ch: 0 bottom mic (ADC1), 1 top (ADC3) */
static bool mic_ch_forced;                              /* lv_mic_ch given: iOS's data source does not change it */
static volatile uint8_t *mic_lpi;
#define MIC_FIFO        9600                            /* frames, 200 ms, mono */
#define MIC_PRIME       2400                            /* frames held before iOS gets any (again after an underrun) */
static int16_t mic_fifo[MIC_FIFO];
static uint32_t mic_head, mic_tail, mic_under, mic_over, mic_pulled;
static bool mic_flowing;
static IOLock *mic_lock;
static volatile bool mic_want;

static int
mic_pw(uint32_t reg, uint8_t v)
{
	uint8_t b = v;
	return lv_pmic_byte(1, 0x30000u | reg, &b);
}

static int
mic_pr(uint32_t reg)
{
	uint8_t b = 0;
	int r = lv_pmic_byte(0, 0x30000u | reg, &b);
	return r == 0 ? b : -1;
}

/* read-modify-write of a codec PMIC register; false (and logged) if either access fails */
static bool
mic_pm(uint32_t reg, uint8_t mask, uint8_t val)
{
	int v = mic_pr(reg);
	if (v < 0) {
		LOG("LVMIC: PMIC %#x read failed", reg);
		return false;
	}
	int r = mic_pw(reg, (uint8_t)((v & ~mask) | (val & mask)));
	if (r != 0) {
		LOG("LVMIC: PMIC %#x write failed (%d)", reg, r);
		return false;
	}
	return true;
}

static uint32_t
mic_dr(uint32_t off)
{
	return *(volatile uint32_t *)(mic_dc + off) & 0xFF;
}

static void
mic_dw(uint32_t off, uint32_t mask, uint32_t val)
{
	uint32_t v = (mic_dr(off) & ~mask) | (val & mask);
	*(volatile uint32_t *)(mic_dc + off) = v;
	__asm__ volatile ("dsb sy" ::: "memory");
}

/* AFE clock set (service level): id, Hz, on */
static bool
mic_clock(const char *what, uint32_t id, uint32_t hz, bool on)
{
	uint32_t pl[13];
	bzero(pl, sizeof(pl));
	pl[0] = 12 + 20;
	pl[4] = 0x0001028Fu;                            /* AFE_MODULE_CLOCK_SET */
	pl[5] = 0x00010290u;                            /* AFE_PARAM_ID_CLOCK_SET */
	pl[6] = 20;
	pl[7] = 1;
	pl[8] = id;
	pl[9] = hz;
	pl[10] = 1;                                     /* COUPLE_NO, root default */
	pl[11] = on ? 1 : 0;
	return apr_call(what, 4, 0, 0, 0x000100F3u, pl, 48, NULL);
}

static uint32_t mic_sd = 1, mic_stereo = 1;

static bool
mic_i2s(void)
{
	uint8_t pl[4 + 12 + 12 + 20];
	bzero(pl, sizeof(pl));
	*(uint16_t *)(pl + 0) = MIC_PORT;
	*(uint16_t *)(pl + 2) = 12 + 20;
	*(uint32_t *)(pl + 16) = 0x0001020Cu;           /* AFE_MODULE_AUDIO_DEV_INTERFACE */
	*(uint32_t *)(pl + 20) = 0x0001020Du;           /* AFE_PARAM_ID_I2S_CONFIG */
	*(uint16_t *)(pl + 24) = 20;
	*(uint32_t *)(pl + 28) = 1;
	*(uint16_t *)(pl + 32) = 16;                    /* bit width */
	*(uint16_t *)(pl + 34) = (uint16_t)mic_sd;      /* channel mode: 1 SD0, 2 SD1, 5 QUAD01 (lv_mic_sd) */
	*(uint16_t *)(pl + 36) = (uint16_t)mic_stereo;  /* the two mics (lv_mic_stereo) */
	*(uint16_t *)(pl + 38) = 1;                     /* WS internal */
	*(uint32_t *)(pl + 40) = 48000;
	return apr_call("LVMIC AFE I2S config 0x1035", 4, 0, 0, 0x000100EFu, pl, sizeof(pl), NULL);
}

static bool
mic_port(bool start)
{
	uint16_t pl[2] = { MIC_PORT, 0 };
	return apr_call(start ? "LVMIC AFE start 0x1035" : "LVMIC AFE stop 0x1035", 4, 0, 0, start ? 0x000100E5u : 0x000100E6u,
	           pl, 4, NULL);
}

static void
mic_read(unsigned i)
{
	uint32_t w[5] = { (uint32_t)(mic_pa + 4096u * i), 1 /* SID 1 */, mic_handle, 4096, i };
	(void)apr_send_p(7, MIC_ASM, MIC_ASM, 0x00010DACu, w, sizeof(w));     /* ASM_DATA_CMD_READ_V2 */
}

static uint32_t
mic_isqrt(uint64_t v)
{
	uint64_t r = 0, b = 1ULL << 62;
	while (b > v) {
		b >>= 2;
	}
	while (b != 0) {
		if (v >= r + b) {
			v -= r + b;
			r = (r >> 1) + b;
		} else {
			r >>= 1;
		}
		b >>= 2;
	}
	return (uint32_t)r;
}

void lv_mic_read_done(const uint32_t *p, uint32_t n);
void
lv_mic_read_done(const uint32_t *p, uint32_t n)
{
	if (!mic_on || n < 6 || mic_va == NULL) {
		return;
	}
	uint32_t st = p[0], lsw = p[1], size = p[4], off = p[5];
	mic_reads++;
	if (st != 0 || lsw < (uint32_t)mic_pa || lsw >= (uint32_t)mic_pa + MIC_BUF_N * 4096u) {
		mic_bad++;
		return;
	}
	unsigned b = (lsw - (uint32_t)mic_pa) / 4096u;
	uint8_t *buf = mic_va + 4096u * b;
	if (mic_reads == 1) {
		LOG("LVMIC: first READ_DONE: %u words: status %u addr %#x size %u offset %u flags %#x frames %u", n, st, lsw, size, off,
		    n > 8 ? p[8] : 0, n > 9 ? p[9] : 0);
	}
	for (uintptr_t a = (uintptr_t)buf; a < (uintptr_t)buf + 4096u; a += 64) {
		__asm__ volatile ("dc civac, %0" :: "r"(a) : "memory");     /* the ADSP wrote DRAM */
	}
	__asm__ volatile ("dsb sy" ::: "memory");
	if (off < 4096u && size <= 4096u - off) {
		const int16_t *x = (const int16_t *)(buf + off);
		uint32_t frames = size / 4;
		if (!mic_first_set && frames >= 4) {
			for (unsigned i = 0; i < 8; i++) {
				mic_first[i] = x[i];
			}
			mic_first_set = true;
		}
		/* Goertzel at 1 kHz: 48 samples a cycle, coefficient 2 cos(2 pi / 48) in Q14 */
		const int64_t coef = 32488;
		for (unsigned c = 0; c < 2; c++) {
			int64_t s1 = 0, s2 = 0;
			uint64_t sq = 0;
			for (uint32_t f = 0; f < frames; f++) {
				int64_t v = x[2 * f + c];
				sq += (uint64_t)(v * v);
				int64_t s0 = (v >> 2) + ((coef * s1) >> 14) - s2;
				s2 = s1;
				s1 = s0;
			}
			int64_t pw = s1 * s1 + s2 * s2 - ((coef * s1) >> 14) * s2;
			mic_sq[c] += frames != 0 ? sq / frames : 0;
			mic_g[c] += pw > 0 ? (uint64_t)pw / (frames != 0 ? frames : 1) : 0;
		}
		mic_nb++;
		if (mic_lock != NULL) {
			IOLockLock(mic_lock);
			for (uint32_t f = 0; f < frames; f++) {
				if (mic_tail - mic_head >= MIC_FIFO) {
					mic_head++;             /* full: drop the oldest */
					mic_over++;
				}
				mic_fifo[mic_tail++ % MIC_FIFO] = x[2 * f + (mic_ch & 1)];
			}
			IOLockUnlock(mic_lock);
		}
	}
	mic_read(b);
}

static void
mic_report(const char *when)
{
	if (mic_nb == 0) {
		LOG("LVMIC %s: no buffers (reads %u, bad %u)", when, mic_reads, mic_bad);
		return;
	}
	LOG("LVMIC %s: %u buffers | mic1 rms %u 1kHz %u | mic2 rms %u 1kHz %u | reads %u bad %u", when, mic_nb,
	    mic_isqrt(mic_sq[0] / mic_nb), mic_isqrt(mic_g[0] / mic_nb), mic_isqrt(mic_sq[1] / mic_nb), mic_isqrt(mic_g[1] / mic_nb),
	    mic_reads, mic_bad);
	mic_sq[0] = mic_sq[1] = mic_g[0] = mic_g[1] = 0;
	mic_nb = 0;
}

/* the IOAudio2 "Codec" engine (LavenderIOAudio2.cpp): ask for the capture, take N frames (zeros until primed) */
extern "C" void
lv_mic_running(bool on)
{
	mic_want = on;
}

/* iOS's data source on "Codec": 0 the bottom mic, 1 the top one */
extern "C" void
lv_mic_select(uint32_t ch)
{
	if (!mic_ch_forced) {
		mic_ch = ch & 1;
	}
}

extern "C" void
lv_mic_pull(int16_t *out, uint32_t n)
{
	if (mic_lock == NULL || !mic_live) {
		bzero(out, n * 2);
		return;
	}
	IOLockLock(mic_lock);
	uint32_t fill = mic_tail - mic_head;
	if (!mic_flowing && fill >= MIC_PRIME) {
		mic_flowing = true;
	}
	if (mic_flowing && fill >= n) {
		for (uint32_t i = 0; i < n; i++) {
			out[i] = mic_fifo[mic_head++ % MIC_FIFO];
		}
		mic_pulled += n;
	} else {
		bzero(out, n * 2);
		if (mic_flowing) {
			mic_under++;
			mic_flowing = false;
		}
	}
	IOLockUnlock(mic_lock);
}

/* poll the ADSP for MS milliseconds, a report every 500 ms */
static void
mic_run_for(unsigned msecs, const char *what)
{
	unsigned t0 = ms(), last = t0;
	while (ms() - t0 < msecs) {
		if (!glink_poll()) {
			IODelay(200);
		}
		qrtr_poll();
		if (ms() - last >= 500) {
			last = ms();
			mic_report(what);
		}
	}
}

static void a4b_play(void);

/* the capture: codec powered, AFE/ADM/ASM up, reads queued; false: mic_stop() undoes what was done */
static bool
mic_start(bool verbose)
{
	uint32_t st;
	(void)PE_parse_boot_argn("lv_mic_gain", &mic_gain, sizeof(mic_gain));
	if (PE_parse_boot_argn("lv_mic_ch", &mic_ch, sizeof(mic_ch))) {
		mic_ch_forced = true;
	}
	(void)PE_parse_boot_argn("lv_mic_sd", &mic_sd, sizeof(mic_sd));
	(void)PE_parse_boot_argn("lv_mic_stereo", &mic_stereo, sizeof(mic_stereo));
	mic_gain &= 0xF;
	if (lp_smmu == NULL) {
		lpass_smmu_dump();
	}
	if (!lpass_smmu_sid1()) {
		return false;
	}
	if (mic_va == NULL) {
		mic_va = (uint8_t *)topaz_pool_alloc(MIC_BUF_N * 4096, &mic_pa);
		mic_dc = (volatile uint8_t *)ml_io_map(0x152C0000, 0x1000);
		mic_lpi = (volatile uint8_t *)ml_io_map(0x15078000, 0x1000);
		mic_lock = IOLockAlloc();
	}
	volatile uint8_t *lpi = mic_lpi;
	if (mic_va == NULL || mic_dc == NULL || lpi == NULL || mic_lock == NULL) {
		LOG("LVMIC: no buffers / maps");
		mic_dc = NULL;
		return false;
	}
	mic_reads = mic_bad = mic_nb = 0;
	mic_sq[0] = mic_sq[1] = mic_g[0] = mic_g[1] = 0;
	mic_first_set = false;
	mic_head = mic_tail = mic_under = mic_over = mic_pulled = 0;
	mic_flowing = false;
	bzero(mic_va, MIC_BUF_N * 4096);
	for (uintptr_t a = (uintptr_t)mic_va; a < (uintptr_t)mic_va + MIC_BUF_N * 4096u; a += 64) {
		__asm__ volatile ("dc civac, %0" :: "r"(a) : "memory");
	}
	__asm__ volatile ("dsb sy" ::: "memory");
	LOG("LVMIC: INT_MCLK0 9.6 MHz");
	if (!(mic_mclk = mic_clock("LVMIC MCLK on", 0x305, 9600000, true))) {
		return false;
	}
	if (verbose) LOG("LVMIC: dig codec 0x24 %#x 0x28 %#x 0xA4 %#x 0x10 %#x 0x1A0 %#x 0x28C %#x", mic_dr(0x24), mic_dr(0x28), mic_dr(0xA4),
	    mic_dr(0x10), mic_dr(0x1A0), mic_dr(0x28C));
	LOG("LVMIC: LPI pins 18-25 (PDM)");
	{
		static const uint32_t pin_off[] = { 0x00, 0x10, 0x30, 0x50, 0x70 };
		for (unsigned i = 0; i < sizeof(pin_off) / sizeof(pin_off[0]); i++) {
			*(volatile uint32_t *)(lpi + pin_off[i]) = 0x2C4;
			*(volatile uint32_t *)(lpi + pin_off[i] + 4) = 0x2;
		}
		*(volatile uint32_t *)(lpi + 0x20) = 0xC4;
		*(volatile uint32_t *)(lpi + 0x24) = 0x0;
		__asm__ volatile ("dsb sy" ::: "memory");
	}
	/* PM660L L7 (mic bias supply) is left alone: it is also the USB PHY's vdda33 and is on (switching it off dropped USB) */
	/* the peripheral reset clears master bias (F146) and the codec top clock (F048): reset first, clocks after */
	LOG("LVMIC: codec reset pulse + defaults + mic bias 2.6 V");
	(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x01) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x01));
	(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x00) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x00));
	(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DA, 0x0F) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DA, 0x0F) | mic_pw(0xF165, 0x4C));
	LOG("LVMIC: codec clocks");
	if (!mic_pm(0xF146, 0x30, 0x30)) {
		return false;
	}
	mic_dw(0x28, 0x03, 0x03);
	mic_dw(0xA4, 0x01, 0x01);
	mic_dw(0x24, 0x01, 0x01);
	if (!mic_pm(0xF046, 0x80, 0x80) || !mic_pm(0xF048, 0x0C, 0x0C)) {
		return false;
	}
	(void)mic_pw(0xF141, 0xA0);
	(void)mic_pm(0xF140, 0x40, 0x00);
	LOG("LVMIC: INT3 bit clock, I2S config, port start");
	if (!(mic_bclk = mic_clock("LVMIC INT3 IBIT on", 0x112, 1536000, true)) || !mic_i2s() || !(mic_portup = mic_port(true))) {
		return false;
	}
	LOG("LVMIC: digital path: DEC1 <- ADC1, DEC2 <- ADC2, ADC not DMIC, TX I2S");
	mic_dw(0x1A0, 0x3F, 0x11);
	mic_dw(0x28C, 0x01, 0x00);
	mic_dw(0x2AC, 0x01, 0x00);
	mic_dw(0x10, 0x30, 0x30);  /* TX I2S clock on + 16-bit slots (the AFE port is 16 bit) */
	mic_dw(0x1C, 0x04, 0x04);                       /* CDC_CONN */
	LOG("LVMIC: external mic bias on");
	(void)(mic_pm(0xF145, 0x02, 0x02) && mic_pm(0xF140, 0x40, 0x00) && mic_pm(0xF140, 0x80, 0x80));
	LOG("LVMIC: DEC1/DEC2 on");
	for (uint32_t d = 0; d < 0x40; d += 0x20) {
		mic_dw(0x288 + d, 0x01, 0x01);
		mic_dw(0x28C + d, 0x30, 0x20);
	}
	(void)mic_pw(0xF166, 0x42);
	mic_dw(0x18, 0x03, 0x03);
	for (uint32_t d = 0; d < 0x40; d += 0x20) {
		mic_dw(0x28C + d, 0x08, 0x00);
		*(volatile uint32_t *)(mic_dc + 0x284 + d) = 0x02;
	}
	LOG("LVMIC: ADC1 (handset mic) and ADC3 (second mic), gain %u", mic_gain);
	(void)(mic_pm(0xF160, 0x78, (uint8_t)(mic_gain << 3)) && mic_pm(0xF167, 0x78, (uint8_t)(mic_gain << 3)));
	(void)(mic_pm(0xF049, 0x20, 0x20) && mic_pm(0xF04A, 0x10, 0x10));
	IOSleep(10);
	(void)mic_pm(0xF163, 0x30, 0x30);
	(void)(mic_pm(0xF050, 0x03, 0x00) && mic_pm(0xF051, 0x03, 0x00));
	IOSleep(1);
	(void)(mic_pm(0xF160, 0x80, 0x80) && mic_pm(0xF167, 0x80, 0x80));
	IOSleep(12);
	(void)mic_pm(0xF163, 0x30, 0x00);
	IOSleep(40);
	for (uint32_t d = 0; d < 0x40; d += 0x20) {
		mic_dw(0x288 + d, 0x01, 0x00);          /* unmute */
	}
	if (verbose) {
		static const uint16_t dr[] = { 0x04, 0x0C, 0x10, 0x18, 0x1C, 0x24, 0x28, 0xA4, 0x1A0, 0x1C8, 0x280, 0x284, 0x288, 0x28C, 0x290,
			0x2A4, 0x2A8, 0x2AC, 0x2B0 };
		static const uint16_t pr[] = { 0xF046, 0xF048, 0xF049, 0xF04A, 0xF050, 0xF051, 0xF0DA, 0xF140, 0xF141, 0xF142, 0xF143,
			0xF145, 0xF146, 0xF160, 0xF161, 0xF162, 0xF163, 0xF164, 0xF165, 0xF166, 0xF167 };
		char line[400];
		int k = 0;
		for (unsigned i = 0; i < sizeof(dr) / sizeof(dr[0]) && k < 380; i++) {
			k += snprintf(line + k, sizeof(line) - (size_t)k, " %x=%x", dr[i], mic_dr(dr[i]));
		}
		LOG("LVMIC: dig codec:%s", line);
		k = 0;
		for (unsigned i = 0; i < sizeof(pr) / sizeof(pr[0]) && k < 380; i++) {
			k += snprintf(line + k, sizeof(line) - (size_t)k, " %x=%x", pr[i], mic_pr(pr[i]) & 0xFF);
		}
		LOG("LVMIC: PMIC codec:%s", line);
		k = 0;
		for (unsigned i = 0; i < 8; i++) {
			k += snprintf(line + k, sizeof(line) - (size_t)k, " g%u=%x/%x", 18 + i, *(volatile uint32_t *)(lpi + 0x10 * i),
			    *(volatile uint32_t *)(lpi + 0x10 * i + 4));
		}
		LOG("LVMIC: LPI pins:%s", line);
	}
	{
		uint32_t m[5] = { 3 | (1u << 16), 0, (uint32_t)mic_pa, 1, MIC_BUF_N * 4096u };
		if (!apr_call("LVMIC ASM map", 7, 0, 0, 0x00010D92u, m, 20, &st) || apr_got_opcode != 0x00010D93u || apr_got_n < 1) {
			return false;
		}
		mic_handle = apr_got_p[0];
		mic_mapped = true;
	}
	{
		uint32_t o[5] = { 0, 0, 0x00010BE4u, 0x00010DA5u, 16 };       /* mode, src endpoint, preproc, PCM v2, 16 bit */
		if (!apr_call("LVMIC ASM open read", 7, MIC_ASM, MIC_ASM, 0x00010DB4u, o, sizeof(o), &st)) {
			return false;
		}
		mic_asm_open = true;
	}
	{
		uint8_t e[36];
		bzero(e, sizeof(e));
		*(uint32_t *)(e + 0) = 0x00010DA3u;     /* ASM_PARAM_ID_ENCDEC_ENC_CFG_BLK_V2 */
		*(uint32_t *)(e + 4) = 28;
		*(uint32_t *)(e + 8) = 0;               /* frames per buffer */
		*(uint32_t *)(e + 12) = 20;
		*(uint16_t *)(e + 16) = 2;
		*(uint16_t *)(e + 18) = 16;
		*(uint32_t *)(e + 20) = 48000;
		*(uint16_t *)(e + 24) = 1;              /* signed */
		e[28] = 1;
		e[29] = 2;
		if (!apr_call("LVMIC ASM enc cfg", 7, MIC_ASM, MIC_ASM, 0x00010C10u, e, sizeof(e), &st)) {
			return false;
		}
	}
	{
		uint8_t a[28];
		bzero(a, sizeof(a));
		*(uint16_t *)(a + 2) = 2;                       /* LIVE_REC */
		*(uint16_t *)(a + 4) = MIC_PORT;
		*(uint16_t *)(a + 6) = 0xFFFF;
		*(uint32_t *)(a + 8) = 0x00010312u;             /* NULL COPP */
		*(uint16_t *)(a + 12) = 2;
		*(uint16_t *)(a + 14) = 16;
		*(uint32_t *)(a + 16) = 48000;
		a[20] = 1;
		a[21] = 2;
		if (!apr_call("LVMIC ADM open", 8, MIC_PORT, MIC_PORT, 0x00010326u, a, sizeof(a), &st) || apr_got_n < 2) {
			return false;
		}
		mic_copp = (uint16_t)apr_got_p[1];
		mic_adm_open = true;
	}
	{
		uint32_t mm[4] = { 1 /* AUDIO_TX */, 1, 2u | (1u << 16), mic_copp };
		if (!apr_call("LVMIC ADM matrix map", 8, 0, 0, 0x00010325u, mm, sizeof(mm), &st)) {
			return false;
		}
	}
	mic_on = true;
	for (unsigned i = 0; i < MIC_BUF_N; i++) {
		mic_read(i);
	}
	{
		uint32_t r[3] = { 0, 0, 0 };
		if (!apr_call("LVMIC ASM run", 7, MIC_ASM, MIC_ASM, 0x00010DAAu, r, sizeof(r), &st)) {
			return false;
		}
	}
	mic_live = true;
	return true;
}

/* everything mic_start() brought up, codec first, in reverse order */
static void
mic_stop(void)
{
	uint32_t st;
	mic_on = false;
	mic_live = false;
	if (mic_asm_open) {
		(void)apr_call("LVMIC ASM pause", 7, MIC_ASM, MIC_ASM, 0x00010BD3u, NULL, 0, &st);
	}
	if (mic_adm_open) {
		(void)apr_call("LVMIC ADM close", 8, MIC_PORT, mic_copp, 0x00010327u, NULL, 0, &st);
	}
	if (mic_asm_open) {
		(void)apr_call("LVMIC ASM close", 7, MIC_ASM, MIC_ASM, 0x00010BCDu, NULL, 0, &st);
	}
	if (mic_mapped) {
		(void)apr_call("LVMIC ASM unmap", 7, 0, 0, 0x00010D94u, &mic_handle, 4, &st);
	}
	if (mic_dc != NULL) {
		for (uint32_t d = 0; d < 0x40; d += 0x20) {
			mic_dw(0x288 + d, 0x01, 0x01);
		}
		(void)(mic_pm(0xF160, 0x80, 0x00) | mic_pm(0xF167, 0x80, 0x00));
		(void)(mic_pm(0xF04A, 0x10, 0x00) | mic_pm(0xF049, 0x20, 0x00));
		mic_dw(0x18, 0x03, 0x00);
		(void)mic_pm(0xF140, 0xC0, 0x00);
		(void)mic_pm(0xF048, 0x0C, 0x00);
	}
	if (mic_portup) {
		(void)mic_port(false);
	}
	if (mic_bclk) {
		(void)mic_clock("LVMIC INT3 IBIT off", 0x112, 1536000, false);
	}
	if (mic_mclk) {
		(void)mic_clock("LVMIC MCLK off", 0x305, 9600000, false);
	}
	LOG("LVMIC: off: %u reads (%u bad); iOS took %u frames, %u underruns, %u frames dropped", mic_reads, mic_bad, mic_pulled,
	    mic_under, mic_over);
	mic_mclk = mic_bclk = mic_portup = mic_mapped = mic_asm_open = mic_adm_open = mic_live = false;
	mic_copp = 0xFFFF;
}

static void
mic_test(uint32_t lv_mic)
{
	LOG("LVMIC: lv_mic %#x - SPMI owners of the codec (slave 3, 0xF0 / 0xF1)", lv_mic);
	lv_pmic_owners(0x3F0);
	lv_pmic_owners(0x3F1);
	if ((lv_mic & 2) == 0) {
		return;
	}
	LOG("LVMIC: codec ids next (SPMI reads of 0xF004/5, 0xF104/5)");
	LOG("LVMIC: digital part type %d subtype %d, analog part type %d subtype %d rev %d %d %d %d", mic_pr(0xF004), mic_pr(0xF005),
	    mic_pr(0xF104), mic_pr(0xF105), mic_pr(0xF100), mic_pr(0xF101), mic_pr(0xF102), mic_pr(0xF103));
	if ((lv_mic & 4) == 0) {
		return;
	}
	if (mic_start(true)) {
		mic_run_for(1000, "quiet");
		LOG("LVMIC first samples: %d %d %d %d %d %d %d %d", mic_first[0], mic_first[1], mic_first[2], mic_first[3], mic_first[4],
		    mic_first[5], mic_first[6], mic_first[7]);
		LOG("LVMIC: tone on the speaker now");
		(void)lv_amp_setup();
		a4b_play();                                     /* polls the ADSP: our reads keep going */
		mic_report("tone");
		mic_run_for(500, "after");
	}
	mic_stop();
}

/* called from the thread's loop: follow what the "Codec" engine wants; a level line every 5 s while it records */
static void
mic_poll(void)
{
	static bool failed;
	static unsigned last;
	if (apr_core_state != 1 || failed) {
		return;
	}
	if (mic_want && !mic_live) {
		if (!mic_start(false)) {
			LOG("LVMIC: capture for iOS failed - stopping what was started, no more tries");
			mic_stop();
			failed = true;
		}
		last = ms();
	} else if (!mic_want && mic_live) {
		mic_report("iOS");
		mic_stop();
	} else if (mic_live && ms() - last >= 5000) {
		last = ms();
		mic_report("iOS");
	}
}

static uint16_t snd_copp = 0xFFFF;'''
sub('''
static uint16_t snd_copp = 0xFFFF;''', MIC)

# the capture for iOS follows the "Codec" engine (mic_poll), next to the speaker's snd_poll
sub('''		snd_poll();
''', '''		snd_poll();
		mic_poll();                             /* lavender: mk_mic.py */
''')

# run it once from the audio thread when the ADSP core is READY (after the A4 test hook)
sub('''				a4a_test();
			}
		}''', '''				a4a_test();
			}
		}
		{
			static bool mic_done;                   /* lavender: mk_mic.py */
			uint32_t lv_mic = 0;
			if (!mic_done && apr_versions_asked && apr_core_state == 1 &&
			    PE_parse_boot_argn("lv_mic", &lv_mic, sizeof(lv_mic)) && lv_mic != 0) {
				mic_done = true;
				IOSleep(200);
				mic_test(lv_mic);
			}
		}''')
open(path, 'w', newline='\n').write(s)
print('ok')
