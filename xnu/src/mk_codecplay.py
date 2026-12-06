"""lavender: play iOS's "Codec" output on the headphones or the earpiece (patch 1279, AUDIO-PLAN A11).

The speaker stream (ASM session 1 -> ADM -> AFE PRIMARY_MI2S_RX, snd_start / snd_poll) gets a mode: 1 speaker,
2 headphones, 3 earpiece. Modes 2 and 3 play on INT0_MI2S_RX (mono, the earpiece test's port) and power the
PM660L codec path: codec clocks (MCLK 9.6 MHz, PDM pins, reset, top clocks - as mic_start, shared with it),
then the HPH path (RX1 -> RDAC2 -> HPHL + HPHR DACs -> HPH PAs) or the EAR path. The sequences moved out of
the boot tests into hph_power / ear_power (the tests call them).
LavenderIOAudio2 (mk_codecout.py): while "Codec" runs IO its output periods go to lv_cdc_play; the route is
headphones when the jack control says a plug is in, earpiece when iOS unmutes the Receiver (element 3), else
none; the gain is the iOS volume of that element (1 headphones, 3 Receiver; -64..0 dB, boosts are cut to 0 dB),
applied in software. snd_poll switches the stream when the wanted mode changes (Codec route first, then
Speaker). lv_cdc_vol: RX1 digital gain in dB for modes 2/3 (default 0); lv_ear_gain as for the test.
While the codec plays, mic_start skips its codec reset and mic_stop leaves MCLK and the top clock on.

usage: python mk_codecplay.py XNU_TREE   (after mk_jack.py and mk_codecout.py)
"""
import sys

tree = sys.argv[1]
pa = f'{tree}/iokit/Kernel/arm/TopazAudio.cpp'
pb = f'{tree}/iokit/Kernel/arm/LavenderIOAudio2.cpp'
s = open(pa, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


def cut(start, end, new):
    """replace the text from start up to and including end (both unique)"""
    global s
    assert s.count(start) == 1, (start[:60], s.count(start))
    i = s.index(start)
    j = s.index(end, i)
    assert s.count(end, i) >= 1
    s = s[:i] + new + s[j + len(end):]


# ---- TopazAudio: stream mode state (before lv_snd_play)
sub('''static volatile bool snd_want, snd_on;''', '''static volatile bool snd_want, snd_on;
/* mk_codecplay.py: the stream's mode (0 off, 1 speaker, 2 headphones, 3 earpiece), the "Codec" route iOS wants
 * (0 none, 2, 3), its software gain, and whether the codec path is powered for it */
static volatile int snd_mode, cdc_route;
static volatile int32_t cdc_q15 = 32768;
static bool cdc_on;''')
sub('''	if (snd_lock == NULL || !snd_on) {
		return;
	}
	if (snd_vol < 0) {''', '''	if (snd_lock == NULL || !snd_on || snd_mode != 1) {
		return;
	}
	if (snd_vol < 0) {''')

# lv_cdc_* entry points next to lv_snd_play
sub('''void
a4b_write_done(uint32_t addr_lsw, uint32_t status)''', '''/* mk_codecplay.py: "Codec" output (LavenderIOAudio2): route 0 none / 2 headphones / 3 earpiece, gain Q15, frames */
extern "C" void
lv_cdc_route(uint32_t mode)
{
	cdc_route = mode == 2 || mode == 3 ? (int)mode : 0;
}

extern "C" void
lv_cdc_gain(uint32_t q15)
{
	cdc_q15 = q15 > 32768 ? 32768 : (int32_t)q15;
}

extern "C" void
lv_cdc_play(const int16_t *frames, uint32_t count)
{
	if (snd_lock == NULL || !snd_on || snd_mode < 2) {
		return;
	}
	IOLockLock(snd_lock);
	for (uint32_t i = 0; i < count; i++) {
		if (snd_tail - snd_head >= SND_FIFO) {
			snd_head++;
			snd_over++;
		}
		uint32_t at = snd_tail++ % SND_FIFO;
		snd_fifo[2 * at] = (int16_t)((frames[2 * i] * cdc_q15) >> 15);
		snd_fifo[2 * at + 1] = (int16_t)((frames[2 * i + 1] * cdc_q15) >> 15);
	}
	IOLockUnlock(snd_lock);
}

void
a4b_write_done(uint32_t addr_lsw, uint32_t status)''')

# mic_start / mic_stop share the codec with the playback
sub('''		mic_dc = (volatile uint8_t *)ml_io_map(0x152C0000, 0x1000);
		mic_lpi = (volatile uint8_t *)ml_io_map(0x15078000, 0x1000);
		mic_lock = IOLockAlloc();''', '''		if (mic_dc == NULL) {                   /* mk_codecplay.py: cdc_codec may have mapped them */
			mic_dc = (volatile uint8_t *)ml_io_map(0x152C0000, 0x1000);
		}
		if (mic_lpi == NULL) {
			mic_lpi = (volatile uint8_t *)ml_io_map(0x15078000, 0x1000);
		}
		mic_lock = IOLockAlloc();''')
sub('''	(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x01) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x01));
	(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x00) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x00));
	(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DA, 0x0F) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DA, 0x0F) | mic_pw(0xF165, 0x4C));
	LOG("LVMIC: codec clocks");''', '''	if (!cdc_on) {                                  /* mk_codecplay.py: not under a playing codec */
		(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x01) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x01));
		(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x00) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x00));
		(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DA, 0x0F) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DA, 0x0F));
	}
	(void)mic_pw(0xF165, 0x4C);
	LOG("LVMIC: codec clocks");''')
sub('''		(void)mic_pm(0xF140, 0xC0, 0x00);
		(void)mic_pm(0xF048, 0x0C, 0x00);
	}''', '''		(void)mic_pm(0xF140, 0xC0, 0x00);
		if (!cdc_on) {
			(void)mic_pm(0xF048, 0x0C, 0x00);
		}
	}''')
sub('''	if (mic_mclk) {
		(void)mic_clock("LVMIC MCLK off", 0x305, 9600000, false);
	}
	LOG("LVMIC: off:''', '''	if (mic_mclk && !cdc_on) {
		(void)mic_clock("LVMIC MCLK off", 0x305, 9600000, false);
	}
	LOG("LVMIC: off:''')

# ---- the codec power and the HPH / EAR sequences (before the earpiece test)
CDC = r'''
/* ---- lavender (mk_codecplay.py): the PM660L codec for playback - clocks, then the HPH or EAR path */
static bool cdc_mclk;

static bool
cdc_codec(bool on)
{
	if (on) {
		if (mic_dc == NULL) {                   /* the maps mic_start makes (it keeps these) */
			mic_dc = (volatile uint8_t *)ml_io_map(0x152C0000, 0x1000);
		}
		if (mic_lpi == NULL) {
			mic_lpi = (volatile uint8_t *)ml_io_map(0x15078000, 0x1000);
		}
		if (mic_dc == NULL || mic_lpi == NULL) {
			return false;
		}
		if (mic_live) {                         /* the capture has the codec up already */
			cdc_on = true;
			return true;
		}
		if (!(cdc_mclk = mic_clock("LVCDC MCLK on", 0x305, 9600000, true))) {
			return false;
		}
		static const uint32_t pin_off[] = { 0x00, 0x10, 0x30, 0x50, 0x70 };
		for (unsigned i = 0; i < sizeof(pin_off) / sizeof(pin_off[0]); i++) {
			*(volatile uint32_t *)(mic_lpi + pin_off[i]) = 0x2C4;
			*(volatile uint32_t *)(mic_lpi + pin_off[i] + 4) = 0x2;
		}
		*(volatile uint32_t *)(mic_lpi + 0x20) = 0xC4;
		*(volatile uint32_t *)(mic_lpi + 0x24) = 0x0;
		__asm__ volatile ("dsb sy" ::: "memory");
		(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x01) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x01));
		(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x00) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x00));
		(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DA, 0x0F) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DA, 0x0F));
		bool ok = mic_pm(0xF146, 0x30, 0x30);
		mic_dw(0x28, 0x03, 0x03);
		mic_dw(0xA4, 0x01, 0x01);
		mic_dw(0x24, 0x01, 0x01);
		ok = ok && mic_pm(0xF046, 0x80, 0x80) && mic_pm(0xF048, 0x0C, 0x0C);
		cdc_on = ok;
		return ok;
	}
	cdc_on = false;
	if (!mic_live) {                                /* (a capture that stopped meanwhile left these on for us) */
		(void)mic_pm(0xF048, 0x0C, 0x00);
		(void)mic_clock("LVCDC MCLK off", 0x305, 9600000, false);
	}
	cdc_mclk = false;
	return true;
}

/* digital RX1 (I2S RX 48 kHz 16 bit, RX1 MIX1 <- I2S RX1, muted) and the common PMIC defaults */
static void
cdc_rx1(void)
{
	(void)(mic_pw(0xF1C0, 0xA2) | mic_pw(0xF183, 0xA8) | mic_pw(0xF185, 0xA4) | mic_pw(0xF1A1, 0x10) | mic_pw(0xF1C2, 0x18) |
	    mic_pw(0xF194, 0xFA) | mic_pw(0xF191, 0x12) | mic_pw(0xF192, 0xFF));
	mic_dw(0x0C, 0x2F, 0x23);
	mic_dw(0x50, 0xF0, 0x60);
	mic_dw(0x180, 0x07, 0x03);
	mic_dw(0x54, 0x01, 0x01);
	mic_dw(0x1C, 0x04, 0x04);
	mic_dw(0x0C, 0x10, 0x10);
}

static void
cdc_rx1_off(void)
{
	mic_dw(0x20, 0x01, 0x00);
	mic_dw(0x00, 0x01, 0x01);                       /* RX1 reset pulse */
	mic_dw(0x00, 0x01, 0x00);
	mic_dw(0x0C, 0x10, 0x00);
}

/* RDAC2 <- RX1 and the HPHL / HPHR DACs (both paths use them) */
static void
cdc_dacs(void)
{
	(void)mic_pm(0xF052, 0x03, 0x02);
	(void)(mic_pm(0xF197, 0x08, 0x08) && mic_pm(0xF197, 0x08, 0x00));
	(void)(mic_pm(0xF19B, 0x02, 0x02) && mic_pm(0xF04A, 0x01, 0x01) && mic_pm(0xF049, 0x02, 0x02));
	(void)(mic_pm(0xF19D, 0x02, 0x02) && mic_pm(0xF04A, 0x02, 0x02) && mic_pm(0xF049, 0x01, 0x01));
}

static void
cdc_gain(uint32_t vol)
{
	mic_dw(0x20, 0x01, 0x01);                       /* RX1 interpolator clock */
	*(volatile uint32_t *)(mic_dc + 0x5C) = vol & 0xFF;     /* digital gain, after the interpolator is on */
	__asm__ volatile ("dsb sy" ::: "memory");
}

/* the headphone path (msm_anlg_cdc HPH DAC / PA events, Drax) */
static void
hph_power(bool on, uint32_t vol)
{
	if (on) {
		cdc_rx1();
		(void)mic_pm(0xF04A, 0x01, 0x01);
		(void)(mic_pm(0xF193, 0x80, 0x80) && mic_pm(0xF193, 0x01, 0x01));
		(void)(mic_pm(0xF04A, 0x80, 0x80) && mic_pm(0xF180, 0x01, 0x01));     /* HPH charge pump */
		IOSleep(1);
		cdc_dacs();
		(void)(mic_pm(0xF19B, 0x08, 0x08) && mic_pm(0xF19D, 0x08, 0x08));
		cdc_gain(vol);
		(void)(mic_pm(0xF19B, 0x02, 0x00) && mic_pm(0xF19D, 0x02, 0x00));
		(void)mic_pm(0xF183, 0x20, 0x20);               /* NCP_FBCTRL */
		(void)mic_pm(0xF197, 0x30, 0x30);               /* HPHL + HPHR PA */
		IOSleep(7);
		(void)(mic_pm(0xF19A, 0x04, 0x04) && mic_pm(0xF19C, 0x04, 0x04));
		mic_dw(0x54, 0x01, 0x00);
		return;
	}
	mic_dw(0x54, 0x01, 0x01);
	IOSleep(20);
	(void)(mic_pm(0xF19A, 0x04, 0x00) | mic_pm(0xF19C, 0x04, 0x00));
	(void)mic_pm(0xF196, 0xF0, 0x30);
	(void)mic_pm(0xF197, 0x30, 0x00);
	IOSleep(15);
	(void)(mic_pm(0xF19B, 0x08, 0x00) | mic_pm(0xF19D, 0x08, 0x00));
	(void)(mic_pm(0xF049, 0x03, 0x00) | mic_pm(0xF04A, 0x03, 0x00));
	(void)mic_pm(0xF180, 0x01, 0x00);
	IOSleep(1);
	(void)mic_pm(0xF04A, 0x80, 0x00);
	(void)(mic_pm(0xF193, 0x01, 0x00) | mic_pm(0xF193, 0x80, 0x00));
	cdc_rx1_off();
}

/* the earpiece path ("handset": EAR CP, RX bias, DACs, EAR PA; gain 0..3 = +1.5 .. +6 dB) */
static void
ear_power(bool on, uint32_t gain, uint32_t vol)
{
	static const uint8_t gbits[4] = { 0x06, 0x04, 0x02, 0x00 };    /* Drax: RX_COM_BIAS_DAC 2:1 */
	if (on) {
		cdc_rx1();
		(void)mic_pm(0xF04A, 0x01, 0x01);
		(void)mic_pm(0xF04A, 0x80, 0x80);
		(void)mic_pm(0xF180, 0x10, 0x10);               /* EAR charge pump */
		IOSleep(1);
		(void)(mic_pm(0xF193, 0x80, 0x80) && mic_pm(0xF193, 0x01, 0x01));
		cdc_dacs();
		(void)mic_pm(0xF19E, 0x80, 0x80);               /* EAR PA select */
		(void)(mic_pm(0xF193, 0x08, 0x00) && mic_pm(0xF19A, 0x04, 0x04) && mic_pm(0xF19C, 0x04, 0x04));
		(void)mic_pm(0xF193, 0x06, gbits[gain & 3]);
		(void)(mic_pm(0xF19B, 0x08, 0x08) && mic_pm(0xF19D, 0x08, 0x08));
		cdc_gain(vol);
		(void)(mic_pm(0xF19B, 0x02, 0x00) && mic_pm(0xF19D, 0x02, 0x00));
		(void)mic_pm(0xF19E, 0x40, 0x40);               /* EAR PA on */
		IOSleep(7);
		mic_dw(0x54, 0x01, 0x00);
		return;
	}
	mic_dw(0x54, 0x01, 0x01);
	IOSleep(20);
	(void)(mic_pm(0xF19A, 0x04, 0x00) | mic_pm(0xF19C, 0x04, 0x00));
	(void)mic_pm(0xF19E, 0x40, 0x00);
	IOSleep(7);
	(void)mic_pm(0xF193, 0x08, 0x08);
	(void)(mic_pm(0xF19B, 0x08, 0x00) | mic_pm(0xF19D, 0x08, 0x00));
	(void)(mic_pm(0xF049, 0x03, 0x00) | mic_pm(0xF04A, 0x03, 0x00));
	(void)mic_pm(0xF180, 0x10, 0x00);
	IOSleep(1);
	(void)(mic_pm(0xF04A, 0x80, 0x00) | mic_pm(0xF19E, 0x80, 0x00));
	(void)(mic_pm(0xF193, 0x01, 0x00) | mic_pm(0xF193, 0x80, 0x00));
	cdc_rx1_off();
}
'''
sub('''
/* ---- lavender (mk_ear.py): the earpiece''', CDC + '''
/* ---- lavender (mk_ear.py): the earpiece''')

# the boot tests use the shared sequences
cut('''	LOG("LVEAR: PMIC codec defaults (Cajon 2.0 / Drax table), OCP");''', '''	mic_dw(0x54, 0x01, 0x00);
	ear_dump("on");''', '''	LOG("LVEAR: earpiece path on (gain %u)", gain & 3);
	ear_power(true, gain, vol);
	ear_dump("on");''')
cut('''	LOG("LVEAR: earpiece off");''', '''	mic_dw(0x0C, 0x10, 0x00);
	ear_dump("off");''', '''	LOG("LVEAR: earpiece off");
	ear_power(false, 0, 0);
	ear_dump("off");''')
sub('''	static const uint8_t gbits[4] = { 0x06, 0x04, 0x02, 0x00 };    /* +1.5 / +3 / +4.5 / +6 dB (Drax: RX_COM_BIAS_DAC 2:1) */
''', '')
cut('''	(void)(mic_pw(0xF1C0, 0xA2) | mic_pw(0xF183, 0xA8) | mic_pw(0xF185, 0xA4) | mic_pw(0xF1A1, 0x10) | mic_pw(0xF1C2, 0x18) |
	    mic_pw(0xF194, 0xFA) | mic_pw(0xF191, 0x12) | mic_pw(0xF192, 0xFF));
	LOG("LVHPH: digital RX1 muted, RX bias, HPH charge pump");''', '''	mic_dw(0x54, 0x01, 0x00);
	{''', '''	LOG("LVHPH: HPH path on, RX1 gain %d dB", (int)vol);
	hph_power(true, vol);
	{''')
cut('''	LOG("LVHPH: off");''', '''	mic_dw(0x0C, 0x10, 0x00);
	mic_stop();''', '''	LOG("LVHPH: off");
	hph_power(false, 0);
	mic_stop();''')

# ---- the stream: a mode, the port it plays on, the codec path for modes 2 / 3
sub('''snd_start(void)
{
	uint32_t st;''', '''snd_start(int mode)
{
	uint32_t st;
	const bool spk = mode == 1;''')
sub('''	snd_head = snd_tail = snd_under = snd_over = snd_fed = 0;
	lv_mi2s_pins(true);
	if (!afe_clock(true) || !afe_i2s_config() || !afe_port(true)) {
		return false;
	}''', '''	snd_head = snd_tail = snd_under = snd_over = snd_fed = 0;
	snd_mode = mode;                                /* (snd_stop undoes what was done) */
	if (spk) {
		lv_mi2s_pins(true);
	} else {
		uint32_t vol = 0, gain = 0;
		(void)PE_parse_boot_argn("lv_cdc_vol", &vol, sizeof(vol));
		(void)PE_parse_boot_argn("lv_ear_gain", &gain, sizeof(gain));
		a4_port = 0x102E;                       /* INT0_MI2S_RX, mono */
		a4_ibit = 0x10F;
		a4_mono = true;
		if (!cdc_codec(true)) {
			LOG("A9: codec clocks failed");
			return false;
		}
		if (mode == 2) {
			hph_power(true, vol);
		} else {
			ear_power(true, gain, vol);
		}
	}
	if (!afe_clock(true) || !afe_i2s_config() || !afe_port(true)) {
		return false;
	}''')
sub('''	*(uint16_t *)(a + 2) = 1;
	*(uint16_t *)(a + 4) = 0x1000;
	*(uint16_t *)(a + 6) = 0xFFFF;
	*(uint32_t *)(a + 8) = 0x00010312u;
	*(uint16_t *)(a + 12) = 2;
	*(uint16_t *)(a + 14) = 16;
	*(uint32_t *)(a + 16) = 48000;
	a[20] = 1;
	a[21] = 2;
	if (!apr_call("ADM open", 8, 0x1000, 0x1000, 0x00010326u, a, sizeof(a), &st) || apr_got_n < 2) {''', '''	*(uint16_t *)(a + 2) = 1;
	*(uint16_t *)(a + 4) = a4_port;
	*(uint16_t *)(a + 6) = 0xFFFF;
	*(uint32_t *)(a + 8) = 0x00010312u;
	*(uint16_t *)(a + 12) = spk ? 2 : 1;
	*(uint16_t *)(a + 14) = 16;
	*(uint32_t *)(a + 16) = 48000;
	a[20] = spk ? 1 : 3;                            /* FL FR / FC */
	a[21] = spk ? 2 : 0;
	if (!apr_call("ADM open", 8, a4_port, a4_port, 0x00010326u, a, sizeof(a), &st) || apr_got_n < 2) {''')
sub('''	LOG("A9: stream on; amp SPK_EN %d GLOBAL_EN %d", lv_amp_write(0x0039, 0x01), lv_amp_write(0x0500, 0x01));
	return true;''', '''	if (spk) {
		LOG("A9: stream on; amp SPK_EN %d GLOBAL_EN %d", lv_amp_write(0x0039, 0x01), lv_amp_write(0x0500, 0x01));
	} else {
		LOG("A9: stream on: %s (INT0_MI2S_RX)", mode == 2 ? "headphones" : "earpiece");
	}
	return true;''')
sub('''	LOG("A9: stream off: amp %d %d; fed %u frames, %u silent (under), %u dropped (over)", lv_amp_write(0x0500, 0x00),
	    lv_amp_write(0x0039, 0x00), snd_fed, snd_under, snd_over);
	snd_on = false;''', '''	const int mode = snd_mode;
	if (mode == 1) {
		LOG("A9: stream off: amp %d %d; fed %u frames, %u silent (under), %u dropped (over)", lv_amp_write(0x0500, 0x00),
		    lv_amp_write(0x0039, 0x00), snd_fed, snd_under, snd_over);
	} else {
		LOG("A9: stream off (%s): fed %u frames, %u silent (under), %u dropped (over)", mode == 2 ? "headphones" : "earpiece",
		    snd_fed, snd_under, snd_over);
	}
	snd_on = false;''')
sub('''		(void)apr_call("ADM close", 8, 0x1000, snd_copp, 0x00010327u, NULL, 0, &st);
		snd_copp = 0xFFFF;''', '''		(void)apr_call("ADM close", 8, a4_port, snd_copp, 0x00010327u, NULL, 0, &st);
		snd_copp = 0xFFFF;''')
sub('''	(void)afe_port(false);
	(void)afe_clock(false);
	lv_mi2s_pins(false);
}''', '''	(void)afe_port(false);
	(void)afe_clock(false);
	if (mode == 1) {
		lv_mi2s_pins(false);
	} else if (mode >= 2) {
		if (mode == 2) {
			hph_power(false, 0);
		} else {
			ear_power(false, 0, 0);
		}
		(void)cdc_codec(false);
		a4_port = 0x1000;
		a4_ibit = 0x100;
		a4_mono = false;
	}
	snd_mode = 0;
}''')
sub('''	if (snd_want && !snd_on) {
		if (!snd_start()) {
			LOG("A9: stream start failed - stopping what was started, no more tries");
			snd_stop();
			failed = true;
		}
	} else if (!snd_want && snd_on) {
		snd_stop();
	}''', '''	const int want = cdc_route != 0 ? cdc_route : snd_want ? 1 : 0;    /* mk_codecplay.py: the Codec route first */
	if (snd_on && want != snd_mode) {
		snd_stop();
	}
	if (want != 0 && !snd_on) {
		if (!snd_start(want)) {
			LOG("A9: stream start failed (mode %d) - stopping what was started, no more tries", want);
			snd_stop();
			failed = true;
		}
	}''')
open(pa, 'w', newline='\n').write(s)

# ---- LavenderIOAudio2: feed the Codec output, tell the route and the gain
s = open(pb, newline='').read()
sub('''extern "C" void lv_mic_select(uint32_t ch);''', '''extern "C" void lv_mic_select(uint32_t ch);
extern "C" void lv_cdc_route(uint32_t mode);                            /* TopazAudio.cpp (mk_codecplay.py) */
extern "C" void lv_cdc_gain(uint32_t q15);
extern "C" void lv_cdc_play(const int16_t *frames, uint32_t count);''')
sub('''	uint32_t ovol[4];               /* output volume per element 0..3 (0..140 = -64 .. +6 dB) */''',
    '''	uint32_t ovol[4];               /* output volume per element 0..3 (0..140 = -64 .. +6 dB) */
	void cdcRoute();                /* mk_codecplay.py: tell TopazAudio where the output plays and how loud */''')
sub('''IOReturn
IOAudio2Device::startIO()''', '''/* mk_codecplay.py: headphones when the jack is in, else the earpiece when the Receiver is unmuted; the element's
 * volume as a Q15 gain (boosts cut to 0 dB) */
void
IOAudio2Device::cdcRoute()
{
	if (!duplex) {
		return;
	}
	uint32_t mode = !running ? 0 : a2_jack ? 2 : !rcvMute ? 3 : 0;
	uint32_t v = ovol[mode == 3 ? 3 : 1], g = 32768;
	for (uint32_t i = v; i < 128; i++) {
		g = g * 30935 / 32768;                  /* -0.5 dB a step */
	}
	lv_cdc_gain(g);
	lv_cdc_route(mode);
}

IOReturn
IOAudio2Device::startIO()''')
sub('''		LOG("%s: start IO %s", uid, running ? "ok" : "FAILED");''', '''		LOG("%s: start IO %s", uid, running ? "ok" : "FAILED");
		cdcRoute();''')
sub('''		if (haptic) {
			hap_idle();
		}''', '''		if (haptic) {
			hap_idle();
		}
		cdcRoute();''')
sub('''				int16_t *ob = (int16_t *)oring->getBytesNoCopy(), *oat = ob + head * 2;
				for (uint32_t i = 0; i < first * 2; i++) {
					int32_t v = oat[i] < 0 ? -oat[i] : oat[i];
					opeak = v > opeak ? v : opeak;
				}
				bzero(oat, first * 4);
				if (rest != 0) {
					for (uint32_t i = 0; i < rest * 2; i++) {
						int32_t v = ob[i] < 0 ? -ob[i] : ob[i];
						opeak = v > opeak ? v : opeak;
					}
					bzero(ob, rest * 4);
				}''', '''				int16_t *ob = (int16_t *)oring->getBytesNoCopy(), *oat = ob + head * 2;
				int16_t operiod[A2Period * 2];
				memcpy(operiod, oat, first * 4);
				bzero(oat, first * 4);
				if (rest != 0) {
					memcpy(operiod + first * 2, ob, rest * 4);
					bzero(ob, rest * 4);
				}
				for (uint32_t i = 0; i < A2Period * 2; i++) {
					int32_t v = operiod[i] < 0 ? -operiod[i] : operiod[i];
					opeak = v > opeak ? v : opeak;
				}
				lv_cdc_play(operiod, A2Period);         /* mk_codecplay.py: dropped unless a Codec route plays */''')
sub('''			dev->rcvMute = a->scalarInput[1] != 0;
			LOG("%s: Receiver mute %u", dev->uid, dev->rcvMute);''', '''			dev->rcvMute = a->scalarInput[1] != 0;
			LOG("%s: Receiver mute %u", dev->uid, dev->rcvMute);
			dev->cdcRoute();''')
sub('''			dev->ovol[el] = v;
			LOG("%s: output volume element %u set to %u (%d.%d dB)", dev->uid, el, v, ((int)v - 128) / 2, (v & 1) ? 5 : 0);''',
    '''			dev->ovol[el] = v;
			LOG("%s: output volume element %u set to %u (%d.%d dB)", dev->uid, el, v, ((int)v - 128) / 2, (v & 1) ? 5 : 0);
			dev->cdcRoute();''')
open(pb, 'w', newline='\n').write(s)
print('ok')
