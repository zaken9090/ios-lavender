"""lavender: the vibration motor as iOS's haptics device "Actuator" (patch 1223; boot-arg lv_haptics=0: none).

iPhone X drives its Taptic Engine as an audio device: VirtualAudio routes haptics to the device with UID
"Actuator" (D22 ADT mca5a/audio-haptic: audio-data,actuator, 48 kHz), and CoreHaptics / system sounds play
waveforms into it. lavender has an ERM motor on the PM660 haptics block (stock DT qcom,haptic@c000 on
slave 1: actuator-type erm, play-mode direct, vmax 3200 mV, ilim 800 mA, square wave, brake on). The
bootloader buzzes it at power-on, so it is set up already: only HAP_EN_CTL (0x46, bit 7) and HAP_PLAY
(0x70, bit 7) are written; lv_hap_cfg=1 also writes the DT's set-up (qpnp-haptic registers 0x4c-0x56).
A third IOAudio2 device "Actuator" (1 channel s16 48 kHz) takes the stream: each 5 ms period whose peak is
over lv_hap_level (1500) runs the motor, which stops lv_hap_hold_ms (15) after the last loud period.
At boot the block's registers are logged (read only); lv_hap_test=MS buzzes once for MS ms and logs the
status register while it runs.

usage: python mk_haptics.py XNU_TREE   (after mk_btfast.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderIOAudio2.cpp'
s = open(p, newline='').read()
NL = '\\n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''enum : uint32_t {
	A2Rate = 48000,''', '''/* lavender (mk_haptics.py): the PM660 haptics block, slave 1 at 0xc000 (stock DT qcom,haptic@c000) */
extern "C" int lv_pmic_byte(int write, unsigned addr, uint8_t *val);    /* bsd/dev/sweet_usb.c (SPMI lock) */
#define HAP(r)  ((1u << 16) | (0xc000u + (r)))
static uint32_t hap_on = 1, hap_level = 1500, hap_hold_ms = 15;
static bool hap_enabled, hap_playing;
static uint32_t hap_plays;

static uint8_t
hap_rd(uint8_t r)
{
	uint8_t v = 0;
	(void)lv_pmic_byte(0, HAP(r), &v);
	return v;
}

static int
hap_wr(uint8_t r, uint8_t v)
{
	return lv_pmic_byte(1, HAP(r), &v);
}

static void
hap_dump(const char *why)
{
	IOLog("haptics %s: type %02x subtype %02x status %02x | 46: %02x %02x %02x %02x %02x %02x %02x %02x | "
	    "4e: %02x %02x %02x %02x %02x %02x %02x %02x %02x | 5c: %02x | 70: %02x''' + NL + '''", why, hap_rd(0x04), hap_rd(0x05),
	    hap_rd(0x0a), hap_rd(0x46), hap_rd(0x47), hap_rd(0x48), hap_rd(0x49), hap_rd(0x4a), hap_rd(0x4b), hap_rd(0x4c),
	    hap_rd(0x4d), hap_rd(0x4e), hap_rd(0x4f), hap_rd(0x50), hap_rd(0x51), hap_rd(0x52), hap_rd(0x53), hap_rd(0x54),
	    hap_rd(0x55), hap_rd(0x56), hap_rd(0x5c), hap_rd(0x70));
}

/* the motor on or off (direct mode: the module enabled, then play) */
static void
hap_play(bool on)
{
	if (!hap_on || on == hap_playing) {
		return;
	}
	int r = 0;
	if (on) {
		if (!hap_enabled) {
			r |= hap_wr(0x46, 0x80);
			hap_enabled = r == 0;
		}
		r |= hap_wr(0x70, 0x80);
		hap_plays++;
	} else {
		r |= hap_wr(0x70, 0x00);
	}
	hap_playing = on;
	if (r != 0) {
		static uint32_t told;
		if (told++ < 4) {
			IOLog("haptics: PMIC write failed (%d), motor off for this boot''' + NL + '''", r);
		}
		hap_on = 0;
	}
}

/* module off (after a stream stops; the brake has run by then) */
static void
hap_idle(void)
{
	hap_play(false);
	if (hap_enabled) {
		IODelay(20000);
		(void)hap_wr(0x46, 0x00);
		hap_enabled = false;
	}
}

static void
hap_boot(void)
{
	uint32_t test = 0, cfg = 0;
	PE_parse_boot_argn("lv_haptics", &hap_on, sizeof(hap_on));
	PE_parse_boot_argn("lv_hap_level", &hap_level, sizeof(hap_level));
	PE_parse_boot_argn("lv_hap_hold_ms", &hap_hold_ms, sizeof(hap_hold_ms));
	PE_parse_boot_argn("lv_hap_test", &test, sizeof(test));
	PE_parse_boot_argn("lv_hap_cfg", &cfg, sizeof(cfg));
	if (!hap_on) {
		return;
	}
	hap_dump("at boot");
	if (cfg) {
		/* stock DT, as qpnp-haptic writes it: ERM, square, direct, vmax 3200 / 116 << 1, ilim 800 mA, pwm 505 kHz */
		int r = hap_wr(0x4c, 0x01) | hap_wr(0x4d, 0x01) | hap_wr(0x4e, 0x00) | hap_wr(0x51, (uint8_t)((3200 / 116) << 1)) |
		    hap_wr(0x52, 0x01) | hap_wr(0x56, 0x01);
		hap_dump(r == 0 ? "set up (lv_hap_cfg)" : "set up FAILED");
	}
	if (test != 0 && test <= 2000) {
		hap_play(true);
		IOSleep(test / 2);
		hap_dump("playing (lv_hap_test)");
		IOSleep(test - test / 2);
		hap_idle();
		hap_dump("after the test");
	}
}

enum : uint32_t {
	A2Rate = 48000,''')

sub('''	bool isInput;
	const char *uid;''', '''	bool isInput;
	bool haptic;                    /* lavender (mk_haptics.py): "Actuator", the stream drives the motor */
	const char *uid;''')
sub('''	uint32_t channels() const { return isInput ? 1 : 2; }''', '''	uint32_t channels() const { return isInput || haptic ? 1 : 2; }''')
sub('''	OSArray *c = OSArray::withCapacity(1);
	if (c != NULL) {
		if (!isInput) {''', '''	OSArray *c = OSArray::withCapacity(1);
	if (c != NULL) {
		if (!isInput && !haptic) {''')
sub('''		bzero(ring->getBytesNoCopy(), ring->getLength());
		if (!isInput) {
			lv_snd_running(true);
		}''', '''		bzero(ring->getBytesNoCopy(), ring->getLength());
		if (!isInput && !haptic) {
			lv_snd_running(true);
		}''')
sub('''		setProperty("is running", kOSBooleanFalse);
		if (!isInput) {
			lv_snd_running(false);
		}''', '''		setProperty("is running", kOSBooleanFalse);
		if (!isInput && !haptic) {
			lv_snd_running(false);
		}
		if (haptic) {
			hap_idle();
		}''')
sub('''	int32_t peak = 0;
	for (;;) {''', '''	int32_t peak = 0;
	uint64_t loud_at = 0;
	for (;;) {''')
sub('''			for (uint32_t i = 0; i < A2Period * ch; i++) {
				int32_t v = period[i] < 0 ? -period[i] : period[i];
				peak = v > peak ? v : peak;
			}
			lv_snd_play(period, A2Period);''', '''			int32_t ppeak = 0;
			for (uint32_t i = 0; i < A2Period * ch; i++) {
				int32_t v = period[i] < 0 ? -period[i] : period[i];
				ppeak = v > ppeak ? v : ppeak;
			}
			peak = ppeak > peak ? ppeak : peak;
			if (haptic) {
				/* mk_haptics.py: a loud period runs the motor, quiet for hap_hold_ms stops it */
				if (ppeak > (int32_t)hap_level) {
					loud_at = done;
					hap_play(true);
				} else if (hap_playing && done - loud_at >= (uint64_t)hap_hold_ms * (A2Rate / 1000)) {
					hap_play(false);
				}
			} else {
				lv_snd_play(period, A2Period);
			}''')
sub('''			LOG("%s: peak %d in the last second, %llu frames, %llu late periods, HAL write end %llu", uid, peak, done, late,
			    status()->writeEnd);''', '''			LOG("%s: peak %d in the last second, %llu frames, %llu late periods, HAL write end %llu%s", uid, peak, done, late,
			    status()->writeEnd, haptic ? (hap_playing ? ", motor on" : ", motor off") : "");''')
sub('''static bool
a2publish(IOService *res, bool input, const char *uid, const char *nubName)
{''', '''static bool
a2publish(IOService *res, bool input, const char *uid, const char *nubName, bool haptic = false)
{''')
sub('''	if (d == NULL || !d->initRole(input, uid) || !d->attach(nub)) {''', '''	if (d != NULL) {
		d->haptic = haptic;     /* (before initRole: the ring's size follows channels()) */
	}
	if (d == NULL || !d->initRole(input, uid) || !d->attach(nub)) {''')
sub('''	LOG("published Speaker %d, Hawking %d", s, h);''', '''	LOG("published Speaker %d, Hawking %d", s, h);
	hap_boot();
	if (res != NULL && hap_on) {
		bool a = a2publish(res, false, "Actuator", "lavender-audio-actuator", true);
		LOG("published Actuator %d (haptics: PM660 motor)", a);
	}''')
open(p, 'w', newline='\n').write(s)
print('ok')
