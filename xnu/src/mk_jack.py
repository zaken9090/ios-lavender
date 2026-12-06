"""lavender: the 3.5 mm jack - plug / headset / button detection and a headphone tone (patch 1277, AUDIO-PLAN A7).

Recipe from the lavender kernel (MiCode lavender-q-oss wcd-mbhc-v2.c + msm-analog-cdc.c, PM660L analog codec
"Drax"). The MBHC block of the codec does the work; we poll its real-time interrupt status over SPMI instead of
taking its interrupt (INT_RT_STS F010: bit 7 mechanical switch "HS_DET", 5 button press, 4 release).
Arm (wcd_mbhc_initialise_hw): L_DET pull-up 3, HPHL / GND switch normally closed (DT hphl-swh / gnd-swh = 1),
100K to ground, pull-up comparator, L_DET on, insertion debounce 96 ms, button debounce 16 ms, master bias,
MBHC clock, HS_VREF 1.6 V, button thresholds 75 / 200 / 450 / 500 / 500 mV; mechanical detection type 1
(look for an insertion). The switch status bit goes up when the plug matches the detection type: then the type
flips (as wcd_mbhc_swch_irq_handler does) and the plug is in (or out).
In: tail current, micbias pull-down off, MBHC FSM with MICBIAS2 (external bias, its supply PM660L L7 is
always on), then after 300 ms: a button result or press = headphones (mic ring shorted), HS_COMP 0 = headset.
Out: FSM / button current / micbias off, pull-down on.
Log: "LVJACK: plugged: headset|headphones|high-impedance ...", "LVJACK: removed", "LVJACK: button N down/up".
A codec reset (mic_start) clears the block: a check every second re-arms it with the known state.
boot-arg lv_jack (default 1; 0 = off). lv_hph=1: at the first plug-in, a tone on both earphones (mono RX1 ->
RDAC2 -> HPHL + HPHR DACs -> HPH PAs, INT0_MI2S_RX like the earpiece; quiet: lv_hph_vol RX1 gain dB, default
-10, plus audio_level / audio_secs of the A4 tone); lv_hph=2: at every plug-in.

usage: python mk_jack.py XNU_TREE   (after mk_ear.py)
"""
import sys

path = f'{sys.argv[1]}/iokit/Kernel/arm/TopazAudio.cpp'
s = open(path, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


JACK = r'''
/* ---- lavender (mk_jack.py): the 3.5 mm jack (AUDIO-PLAN A7) - MBHC of the PM660L codec, polled over SPMI */
static bool jk_armed, jk_plugged, jk_dead, jk_tone_done;
static int jk_kind;                                     /* 0 none, 1 headphones, 2 headset, 3 high-impedance */
static int jk_btn = -1;
static uint8_t jk_rt;
static uint32_t jk_raw_lines;
static uint64_t jk_next, jk_check, jk_decide, jk_events_t0, jk_hold;
static uint32_t jk_events;
static const char *const jk_kinds[] = { "none", "headphones", "headset", "high-impedance headphones" };

static void
jk_regs(const char *when)
{
	static const uint16_t pr[] = { 0xF010, 0xF048, 0xF04A, 0xF140, 0xF144, 0xF146, 0xF147, 0xF150, 0xF151, 0xF152, 0xF153,
		0xF154, 0xF155, 0xF156, 0xF157, 0xF158, 0xF159 };
	char line[300];
	int k = 0;
	for (unsigned i = 0; i < sizeof(pr) / sizeof(pr[0]) && k < 280; i++) {
		k += snprintf(line + k, sizeof(line) - (size_t)k, " %x=%x", pr[i], mic_pr(pr[i]) & 0xFF);
	}
	LOG("LVJACK %s:%s", when, line);
}

/* MBHC FSM + MICBIAS2 for a plug that is in (wcd_enable_curr_micbias WCD_MBHC_EN_MB), or all off */
static void
jk_bias(bool on)
{
	if (on) {
		(void)mic_pm(0xF140, 0x04, 0x04);               /* MICB_1_EN tail current */
		(void)mic_pm(0xF144, 0x20, 0x00);               /* micbias pull-down off */
		(void)mic_pm(0xF151, 0x70, 0x00);               /* button current source off */
		(void)mic_pm(0xF151, 0x80, 0x80);               /* FSM on */
		(void)mic_pm(0xF144, 0xC0, 0x80);               /* MICB_CTRL 2: micbias */
	} else {
		(void)mic_pm(0xF151, 0xF0, 0x00);               /* FSM, button current off */
		(void)mic_pm(0xF144, 0xC0, 0x00);
		(void)mic_pm(0xF144, 0x20, 0x20);
		(void)mic_pm(0xF140, 0x04, 0x00);
	}
}

/* wcd_mbhc_initialise_hw; first: the codec bring-up reset as msm_anlg_cdc probe does */
static bool
jk_arm(bool first)
{
	if (first) {
		(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x01) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x01));
		(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DB, 0x00) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DB, 0x00));
		(void)(mic_pw(0xF0D0, 0xA5) | mic_pw(0xF0DA, 0x0F) | mic_pw(0xF1D0, 0xA5) | mic_pw(0xF1DA, 0x0F));
	}
	static const uint8_t thr[5] = { 0x18, 0x40, 0x90, 0xA0, 0xA0 };   /* 75 / 200 / 450 / 500 / 500 mV */
	bool ok = mic_pm(0xF150, 0xC0, 0xC0) &&             /* L_DET pull-up current 3 */
	    mic_pm(0xF150, 0x18, 0x18) &&                   /* HPHL and GND switches normally closed */
	    mic_pm(0xF150, 0x01, 0x01) &&                   /* SW_HPH_LP_100K_TO_GND */
	    mic_pm(0xF150, 0x20, 0x20) &&                   /* pull-up comparator */
	    mic_pm(0xF147, 0x80, 0x80) &&                   /* L_DET_EN */
	    mic_pm(0xF152, 0xFC, 0x68) &&                   /* insertion debounce 96 ms, button 16 ms */
	    mic_pm(0xF146, 0x30, 0x30) &&                   /* master bias */
	    mic_pm(0xF04A, 0x08, 0x08);                     /* MBHC clock */
	for (unsigned i = 0; ok && i < 5; i++) {
		ok = mic_pm(0xF153 + i, 0xFC, thr[i]);
	}
	ok = ok && mic_pm(0xF156, 0x03, 0x01);              /* HS_VREF 1.6 V */
	ok = ok && mic_pm(0xF147, 0x20, jk_plugged ? 0x00 : 0x20);  /* mechanical detection: insertion / removal */
	jk_bias(ok && jk_plugged && jk_kind != 1);
	jk_hold = ms() + 300;
	int rt = mic_pr(0xF010);
	jk_rt = (uint8_t)(rt < 0 ? 0 : rt);
	jk_armed = ok;
	return ok;
}

static void hph_test(void);

static void
jk_poll(void)
{
	static bool started;
	uint32_t on = 1;
	if (jk_dead || ms() < jk_next) {
		return;
	}
	if (!started) {
		started = true;
		(void)PE_parse_boot_argn("lv_jack", &on, sizeof(on));
		if (on == 0) {
			jk_dead = true;
			return;
		}
		if (!jk_arm(true)) {
			LOG("LVJACK: arming failed (SPMI)");
			jk_dead = true;
			return;
		}
		jk_regs("armed");
		jk_check = ms() + 1000;
	}
	jk_next = ms() + (jk_plugged ? 50 : 200);
	if (ms() >= jk_check) {
		jk_check = ms() + 1000;
		int c = mic_pr(0xF147);
		if (c >= 0 && (c & 0x80) == 0) {                /* a codec reset (mic_start) cleared the block */
			(void)jk_arm(false);
			LOG("LVJACK: re-armed after a codec reset (%s)", jk_plugged ? "plug in" : "no plug");
		}
	}
	int r = mic_pr(0xF010);
	if (r < 0) {
		return;
	}
	uint8_t rt = (uint8_t)r, was = jk_rt;
	jk_rt = rt;
	if (rt != was && jk_raw_lines < 40) {
		jk_raw_lines++;
		LOG("LVJACK: rt %02x -> %02x, elect %02x, btn %02x", was, rt, mic_pr(0xF159) & 0xFF, mic_pr(0xF158) & 0xFF);
	}
	if ((rt & 0x80) && ms() >= jk_hold) {
		/* the switch matches the detection type: flip it (wcd_mbhc_swch_irq_handler) */
		int t = mic_pr(0xF147);
		if (t < 0) {
			return;
		}
		bool insertion = (t & 0x20) != 0;
		(void)mic_pm(0xF147, 0x20, insertion ? 0x00 : 0x20);
		jk_hold = ms() + 300;                   /* the comparator follows after the debounce */
		if (ms() - jk_events_t0 > 2000) {
			jk_events_t0 = ms();
			jk_events = 0;
		}
		if (++jk_events > 4) {
			LOG("LVJACK: switch flapping (rt %02x, F147 %02x) - jack polling stops", rt, t & 0xFF);
			jk_regs("flapping");
			jk_bias(false);
			jk_dead = true;
			return;
		}
		if (insertion && !jk_plugged) {
			jk_plugged = true;
			jk_kind = 0;
			jk_btn = -1;
			jk_bias(true);
			jk_decide = ms() + 300;
			LOG("LVJACK: plug in, micbias on, type in 300 ms");
		} else if (!insertion && jk_plugged) {
			jk_plugged = false;
			jk_bias(false);
			LOG("LVJACK: removed (%s)", jk_kinds[jk_kind]);
			jk_kind = 0;
		}
		jk_regs(insertion ? "in" : "out");
		return;
	}
	if (!jk_plugged) {
		return;
	}
	if (jk_kind == 0) {
		if (ms() < jk_decide) {
			return;
		}
		int e = mic_pr(0xF159), b = mic_pr(0xF158);
		if (b > 0 || (rt & 0x20)) {
			jk_kind = 1;                            /* the mic ring is shorted: reads as a held button */
			jk_bias(false);                         /* no mic: FSM / micbias off (no false buttons) */
			(void)mic_pm(0xF147, 0x20, 0x00);       /* still look for the removal */
		} else {
			jk_kind = (e & 0x01) ? 3 : 2;
		}
		LOG("LVJACK: plugged: %s (elect %02x, btn %02x, rt %02x)", jk_kinds[jk_kind], e & 0xFF, b & 0xFF, rt);
		uint32_t hph = 0;
		(void)PE_parse_boot_argn("lv_hph", &hph, sizeof(hph));
		if (hph != 0 && (!jk_tone_done || hph == 2) && apr_core_state == 1) {
			jk_tone_done = true;
			hph_test();
			(void)jk_arm(false);                    /* the tone's codec reset cleared the block */
			jk_regs("after tone");
		}
		return;
	}
	if (jk_kind != 2) {
		return;
	}
	if ((rt & 0x20) && !(was & 0x20)) {
		int b = mic_pr(0xF158);
		jk_btn = b == 0 ? 0 : b == 1 ? 1 : b == 3 ? 2 : b == 7 ? 3 : b == 15 ? 4 : 9;
		LOG("LVJACK: button %d down (result %02x)", jk_btn, b & 0xFF);
	} else if (!(rt & 0x20) && (was & 0x20)) {
		LOG("LVJACK: button %d up", jk_btn);
		jk_btn = -1;
	}
}

/* lv_hph: a tone on both earphones - RX1 (mono, INT0) -> RDAC2 -> HPHL + HPHR DACs -> HPH PAs */
static void
hph_test(void)
{
	uint32_t vol = (uint32_t)-10;
	(void)PE_parse_boot_argn("lv_hph_vol", &vol, sizeof(vol));
	LOG("LVHPH: codec on (mic_start)");
	if (!mic_start(false)) {
		mic_stop();
		return;
	}
	(void)(mic_pw(0xF1C0, 0xA2) | mic_pw(0xF183, 0xA8) | mic_pw(0xF185, 0xA4) | mic_pw(0xF1A1, 0x10) | mic_pw(0xF1C2, 0x18) |
	    mic_pw(0xF194, 0xFA) | mic_pw(0xF191, 0x12) | mic_pw(0xF192, 0xFF));
	LOG("LVHPH: digital RX1 muted, RX bias, HPH charge pump");
	mic_dw(0x0C, 0x2F, 0x23);
	mic_dw(0x50, 0xF0, 0x60);
	mic_dw(0x180, 0x07, 0x03);
	mic_dw(0x54, 0x01, 0x01);
	mic_dw(0x1C, 0x04, 0x04);
	mic_dw(0x0C, 0x10, 0x10);
	(void)mic_pm(0xF04A, 0x01, 0x01);
	(void)(mic_pm(0xF193, 0x80, 0x80) && mic_pm(0xF193, 0x01, 0x01));
	(void)(mic_pm(0xF04A, 0x80, 0x80) && mic_pm(0xF180, 0x01, 0x01));
	IOSleep(1);
	LOG("LVHPH: RDAC2 <- RX1, HPHL / HPHR DACs");
	(void)mic_pm(0xF052, 0x03, 0x02);
	(void)(mic_pm(0xF197, 0x08, 0x08) && mic_pm(0xF197, 0x08, 0x00));
	(void)(mic_pm(0xF19B, 0x02, 0x02) && mic_pm(0xF04A, 0x01, 0x01) && mic_pm(0xF049, 0x02, 0x02));
	(void)(mic_pm(0xF19D, 0x02, 0x02) && mic_pm(0xF04A, 0x02, 0x02) && mic_pm(0xF049, 0x01, 0x01));
	(void)(mic_pm(0xF19B, 0x08, 0x08) && mic_pm(0xF19D, 0x08, 0x08));
	mic_dw(0x20, 0x01, 0x01);                       /* RX1 interpolator clock */
	*(volatile uint32_t *)(mic_dc + 0x5C) = vol & 0xFF;
	__asm__ volatile ("dsb sy" ::: "memory");
	(void)(mic_pm(0xF19B, 0x02, 0x00) && mic_pm(0xF19D, 0x02, 0x00));
	LOG("LVHPH: HPH PAs on, RX1 gain %d dB", (int)vol);
	(void)mic_pm(0xF183, 0x20, 0x20);               /* NCP_FBCTRL */
	(void)mic_pm(0xF197, 0x30, 0x30);
	IOSleep(7);
	(void)(mic_pm(0xF19A, 0x04, 0x04) && mic_pm(0xF19C, 0x04, 0x04));
	mic_dw(0x54, 0x01, 0x00);
	{
		static const uint16_t pr[] = { 0xF049, 0xF04A, 0xF052, 0xF180, 0xF183, 0xF193, 0xF196, 0xF197, 0xF19A, 0xF19B, 0xF19C,
			0xF19D };
		char line[200];
		int k = 0;
		for (unsigned i = 0; i < sizeof(pr) / sizeof(pr[0]) && k < 180; i++) {
			k += snprintf(line + k, sizeof(line) - (size_t)k, " %x=%x", pr[i], mic_pr(pr[i]) & 0xFF);
		}
		LOG("LVHPH on:%s", line);
	}
	a4_port = 0x102E;                               /* INT0_MI2S_RX */
	a4_ibit = 0x10F;
	a4_mono = true;
	a4b_play();
	a4_port = 0x1000;
	a4_ibit = 0x100;
	a4_mono = false;
	LOG("LVHPH: off");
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
	mic_dw(0x20, 0x01, 0x00);
	mic_dw(0x00, 0x01, 0x01);                       /* RX1 reset pulse */
	mic_dw(0x00, 0x01, 0x00);
	mic_dw(0x0C, 0x10, 0x00);
	mic_stop();
}
'''
sub('''
static uint16_t snd_copp = 0xFFFF;''', JACK + '''
static uint16_t snd_copp = 0xFFFF;''')

# poll it from the audio thread, next to the mic engine
sub('''		mic_poll();                             /* lavender: mk_mic.py */
''', '''		mic_poll();                             /* lavender: mk_mic.py */
		jk_poll();                              /* lavender: mk_jack.py */
''')
open(path, 'w', newline='\n').write(s)
print('ok')
