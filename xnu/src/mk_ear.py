"""lavender: the earpiece, a tone test checked by the microphones (patch 1276, AUDIO-PLAN A5; boot-arg lv_ear).

Recipe from the lavender kernel (MiCode lavender-q-oss sdm660_cdc msm-analog-cdc.c / msm-digital-cdc.c, the
"handset" mixer path: RX1 MIX1 INP1 = RX1, RDAC2 MUX = RX1, EAR PA, EAR_S on; PM660L analog codec is "Drax",
analog major revision 2). Path: ASM session 1 -> ADM -> AFE INT0_MI2S_RX (0x102E, mono SD0, INT0 IBIT 0x10F
1.536 MHz) -> SDM660 digital codec I2S RX1 -> RX1 interpolator (CONN_RX1_B1 = RX1, 48 kHz) -> PDM ->
PM660L RDAC2 = RX1, HPHL/HPHR DACs, EAR charge pump, RX bias, EAR PA -> earpiece.

lv_ear=1: once the ADSP core is READY (after the lv_mic test, if any), the mics start (mk_mic.py mic_start),
1 s quiet, the codec's earpiece path powers up as the DAPM sequence does (register read-back logged as LVEAR),
the A4 tone plays on INT0 for audio_secs (quiet and short: audio_secs=1 audio_level=1500), then the path
powers down and the mics stop. The mic lines ("LVMIC ear quiet / ear tone / ear after", 1 kHz level per mic)
say whether the earpiece played: the top mic sits next to it.
lv_ear_gain: EAR PA gain 0..3 = +1.5 / +3 / +4.5 / +6 dB (default 0); lv_ear_vol: RX1 digital gain in dB,
signed (default 0). lv_ear_loop=1: the RX1 mix also goes out on the TX I2S SD1 line (I2S TX3 <- RX_MIX1,
CONN_TX_I2S_SD1_CTL 3:2 = 1); with lv_mic_sd=2 the capture's first channel is then the digital earpiece signal.

usage: python mk_ear.py XNU_TREE   (after mk_mic.py)
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazAudio.cpp'
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


# the A4 tone's AFE port becomes a choice: PRIMARY_MI2S_RX (speaker, default) or INT0_MI2S_RX (earpiece)
sub('''/* AFE_SVC_CMD_SET_PARAM: clock set PRI_MI2S IBIT 1.536 MHz */''',
    '''/* lavender (mk_ear.py): the port the A4 tone plays on - PRIMARY_MI2S_RX + its bit clock, stereo (speaker),
 * or INT0_MI2S_RX + INT0 IBIT, mono (the earpiece test) */
static uint16_t a4_port = 0x1000;
static uint32_t a4_ibit = 0x100;
static bool a4_mono;

/* AFE_SVC_CMD_SET_PARAM: clock set PRI_MI2S IBIT 1.536 MHz */''')
sub('''	pl[8] = 0x100;                                  /* PRI_MI2S_IBIT */''',
    '''	pl[8] = a4_ibit;                                /* PRI_MI2S_IBIT (mk_ear.py: or INT0_MI2S_IBIT) */''')
sub('''	*(uint16_t *)(pl + 0) = 0x1000;                 /* port */''',
    '''	*(uint16_t *)(pl + 0) = a4_port;                /* port */''')
sub('''	*(uint16_t *)(pl + 36) = 1;                     /* stereo */''',
    '''	*(uint16_t *)(pl + 36) = a4_mono ? 0 : 1;       /* stereo (mk_ear.py: mono on INT0) */''')
sub('''	uint16_t pl[2] = { 0x1000, 0 };
	return apr_call(start ? "AFE start" : "AFE stop",''', '''	uint16_t pl[2] = { a4_port, 0 };
	return apr_call(start ? "AFE start" : "AFE stop",''')
# a4b_play: ADM on that port, 1 channel (FC) when mono; the speaker amplifier and MI2S pins only for the speaker
sub('''	amp_list_write("audio_amp");
	if (!lpass_smmu_sid1() || !a4b_buffers()) {''', '''	const bool spk = a4_port == 0x1000;
	if (spk) {
		amp_list_write("audio_amp");
	}
	if (!lpass_smmu_sid1() || !a4b_buffers()) {''')
sub('''	lv_mi2s_pins(true);
	if (!afe_clock(true)) {
		goto pins;''', '''	if (spk) {
		lv_mi2s_pins(true);
	}
	if (!afe_clock(true)) {
		goto pins;''')
sub('''		*(uint16_t *)(a + 2) = 1;                       /* RX path */
		*(uint16_t *)(a + 4) = 0x1000;''', '''		*(uint16_t *)(a + 2) = 1;                       /* RX path */
		*(uint16_t *)(a + 4) = a4_port;''')
sub('''		a[21] = 2;
		if (!apr_call("ADM open", 8, 0x1000, 0x1000, 0x00010326u, a, sizeof(a), &st) || apr_got_n < 2) {
			goto close_asm;''', '''		a[21] = 2;
		if (a4_mono) {
			*(uint16_t *)(a + 12) = 1;
			a[20] = 3;                              /* FC */
			a[21] = 0;
		}
		if (!apr_call("ADM open", 8, a4_port, a4_port, 0x00010326u, a, sizeof(a), &st) || apr_got_n < 2) {
			goto close_asm;''')
sub('''			if (PE_parse_boot_argn("audio_amp_on", on, sizeof(on))) {''', '''			if (!spk) {
				LOG("A4b: tone on port %#x (no speaker amplifier)", a4_port);
			} else if (PE_parse_boot_argn("audio_amp_on", on, sizeof(on))) {''')
sub('''		(void)apr_call("ADM close", 8, 0x1000, copp, 0x00010327u, NULL, 0, &st);''',
    '''		(void)apr_call("ADM close", 8, a4_port, copp, 0x00010327u, NULL, 0, &st);''')
sub('''pins:
	lv_mi2s_pins(false);''', '''pins:
	if (spk) {
		lv_mi2s_pins(false);
	}''')

EAR = r'''
/* ---- lavender (mk_ear.py): the earpiece (AUDIO-PLAN A5), tone test checked by the mics, boot-arg lv_ear */
static void
ear_dump(const char *when)
{
	static const uint16_t dr[] = { 0x0C, 0x1C, 0x20, 0x50, 0x54, 0x5C, 0xA4, 0x180, 0x1C8 };
	static const uint16_t pr[] = { 0xF046, 0xF048, 0xF049, 0xF04A, 0xF052, 0xF146, 0xF180, 0xF183, 0xF185, 0xF193, 0xF194, 0xF197,
		0xF19A, 0xF19B, 0xF19C, 0xF19D, 0xF19E, 0xF1A1, 0xF1C0, 0xF1C2 };
	char line[400];
	int k = 0;
	for (unsigned i = 0; i < sizeof(dr) / sizeof(dr[0]) && k < 380; i++) {
		k += snprintf(line + k, sizeof(line) - (size_t)k, " %x=%x", dr[i], mic_dr(dr[i]));
	}
	LOG("LVEAR %s: dig codec:%s", when, line);
	k = 0;
	for (unsigned i = 0; i < sizeof(pr) / sizeof(pr[0]) && k < 380; i++) {
		k += snprintf(line + k, sizeof(line) - (size_t)k, " %x=%x", pr[i], mic_pr(pr[i]) & 0xFF);
	}
	LOG("LVEAR %s: PMIC codec:%s", when, line);
}

static void
ear_test(void)
{
	uint32_t gain = 0, vol = 0, loop = 0;
	(void)PE_parse_boot_argn("lv_ear_loop", &loop, sizeof(loop));
	(void)PE_parse_boot_argn("lv_ear_gain", &gain, sizeof(gain));
	(void)PE_parse_boot_argn("lv_ear_vol", &vol, sizeof(vol));
	static const uint8_t gbits[4] = { 0x06, 0x04, 0x02, 0x00 };    /* +1.5 / +3 / +4.5 / +6 dB (Drax: RX_COM_BIAS_DAC 2:1) */
	LOG("LVEAR: mics on for the loopback");
	if (!mic_start(false)) {
		mic_stop();
		return;
	}
	mic_run_for(1000, "ear quiet");
	LOG("LVEAR: PMIC codec defaults (Cajon 2.0 / Drax table), OCP");
	(void)(mic_pw(0xF1C0, 0xA2) | mic_pw(0xF183, 0xA8) | mic_pw(0xF185, 0xA4) | mic_pw(0xF1A1, 0x10) | mic_pw(0xF1C2, 0x18) |
	    mic_pw(0xF194, 0xFA) | mic_pw(0xF191, 0x12) | mic_pw(0xF192, 0xFF));
	LOG("LVEAR: digital codec RX1: I2S RX 48 kHz 16 bit, RX1 MIX1 <- I2S RX1, muted");
	mic_dw(0x0C, 0x2F, 0x23);
	mic_dw(0x50, 0xF0, 0x60);
	mic_dw(0x180, 0x07, 0x03);
	mic_dw(0x54, 0x01, 0x01);
	mic_dw(0x1C, 0x04, 0x04);
	mic_dw(0x0C, 0x10, 0x10);
	if (loop) {
		mic_dw(0x1C8, 0x0C, 0x04);              /* I2S TX3 <- RX_MIX1 (TX SD1) */
	}
	LOG("LVEAR: RX1 clock, EAR charge pump, RX bias");
	(void)mic_pm(0xF04A, 0x01, 0x01);
	(void)mic_pm(0xF04A, 0x80, 0x80);
	(void)mic_pm(0xF180, 0x10, 0x10);
	IOSleep(1);
	(void)(mic_pm(0xF193, 0x80, 0x80) && mic_pm(0xF193, 0x01, 0x01));
	LOG("LVEAR: RDAC2 <- RX1, HPHL / HPHR DACs");
	{
		int before = mic_pr(0xF052);
		bool ok = mic_pm(0xF052, 0x03, 0x02);
		LOG("LVEAR: RDAC2 mux F052 %#x -> write %s -> %#x", before, ok ? "ok" : "FAILED", mic_pr(0xF052));
	}
	(void)(mic_pm(0xF197, 0x08, 0x08) && mic_pm(0xF197, 0x08, 0x00));
	(void)(mic_pm(0xF19B, 0x02, 0x02) && mic_pm(0xF04A, 0x01, 0x01) && mic_pm(0xF049, 0x02, 0x02));
	(void)(mic_pm(0xF19D, 0x02, 0x02) && mic_pm(0xF04A, 0x02, 0x02) && mic_pm(0xF049, 0x01, 0x01));
	LOG("LVEAR: EAR PA select, gain %u", gain & 3);
	(void)mic_pm(0xF19E, 0x80, 0x80);
	(void)(mic_pm(0xF193, 0x08, 0x00) && mic_pm(0xF19A, 0x04, 0x04) && mic_pm(0xF19C, 0x04, 0x04));
	(void)mic_pm(0xF193, 0x06, gbits[gain & 3]);
	(void)(mic_pm(0xF19B, 0x08, 0x08) && mic_pm(0xF19D, 0x08, 0x08));
	mic_dw(0x20, 0x01, 0x01);                       /* RX1 interpolator clock */
	*(volatile uint32_t *)(mic_dc + 0x5C) = vol & 0xFF;     /* digital gain, after the interpolator is on */
	__asm__ volatile ("dsb sy" ::: "memory");
	(void)(mic_pm(0xF19B, 0x02, 0x00) && mic_pm(0xF19D, 0x02, 0x00));
	LOG("LVEAR: EAR PA on, RX1 unmuted");
	(void)mic_pm(0xF19E, 0x40, 0x40);
	IOSleep(7);
	mic_dw(0x54, 0x01, 0x00);
	ear_dump("on");
	a4_port = 0x102E;                               /* INT0_MI2S_RX */
	a4_ibit = 0x10F;                                /* INT0_MI2S_IBIT */
	a4_mono = true;
	a4b_play();                                     /* polls the ADSP: the mic reads keep going */
	a4_port = 0x1000;
	a4_ibit = 0x100;
	a4_mono = false;
	mic_report("ear tone");
	LOG("LVEAR: earpiece off");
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
	mic_dw(0x20, 0x01, 0x00);
	mic_dw(0x00, 0x01, 0x01);                       /* RX1 reset pulse */
	mic_dw(0x00, 0x01, 0x00);
	mic_dw(0x0C, 0x10, 0x00);
	mic_dw(0x1C8, 0x0C, 0x00);
	ear_dump("off");
	mic_run_for(500, "ear after");
	mic_stop();
}
'''
sub('''
static uint16_t snd_copp = 0xFFFF;''', EAR + '''
static uint16_t snd_copp = 0xFFFF;''')

# run it once from the audio thread, after the lv_mic test hook
sub('''				mic_test(lv_mic);
			}
		}''', '''				mic_test(lv_mic);
			}
		}
		{
			static bool ear_done;                   /* lavender: mk_ear.py */
			uint32_t lv_ear = 0;
			if (!ear_done && apr_versions_asked && apr_core_state == 1 &&
			    PE_parse_boot_argn("lv_ear", &lv_ear, sizeof(lv_ear)) && lv_ear != 0) {
				ear_done = true;
				IOSleep(200);
				ear_test();
			}
		}''')
open(path, 'w', newline='\n').write(s)
print('ok')
