r"""lavender: the Codec device also runs at 44.1 kHz, and zero time stamps are exact (patch 1433).

Video recording blew up memory (1 GB/s) and never finished the movie. The Camera asks the audio session for 44100 Hz
(D22's codec has it); our devices offered only 48000, so the HAL chose 48000 and CMCapture's audio source rendered
44.1 kHz through a rate converter: input callbacks of 940/941 frames on 1024-frame hardware cycles. For each buffer
BWAudioSourceNode predicts the next callback's host time (this one + frames / 44100) and pads a later one with
silence; the difference is taken unsigned. After a 941-frame buffer the next cycle comes ~87 host ticks *earlier*
than predicted: on Apple's 24 MHz timebase (125/3) the wrapped difference converts to a negative time and is ignored,
on our 19.2 MHz one (625/12) it converts to +1.5e18 ns - billions of frames of silence bzero'd and AAC-encoded.

Now, like the original:
- the Codec device (microphones + receiver/headphone output) offers 44100 and 48000 Hz; the HAL picks 44100 for the
  Camera, CMCapture renders at the hardware rate, no converter, no early callbacks. The microphone data (48 kHz from
  the ADSP) is resampled to 44.1 kHz in the engine (linear, 160/147 steps); the output stream the other way;
- zero time stamps are exact: host time = start + frames x 1e9 / rate in host ticks, computed in 128 bits from the
  timebase (48000 Hz = exactly 400 ticks a frame here), not truncated nanoseconds converted again. Engine deadlines
  use the same;
- at 44.1 kHz a frame is 435.37 ticks, so the HAL's cycle times round to either side of CMCapture's prediction and
  the same wrap happened on every early cycle (seen: 1024-frame buffers padded with 1,022,403,897 frames). The
  44.1 kHz device clock runs lv_a2_slow_ppm (default 20) below nominal - every cycle ~9 ticks later than predicted;
  the resamplers take 20 ppm more microphone samples a frame (and give the output 20 ppm more), so the ADSP FIFOs
  stay level.
A rate change (HAL selector 4) stops and restarts a running engine, republishes the device's properties and sends the HAL
a 'conf' (it re-reads the stream formats, acks with selector 3) and 'prop' notifications (the device's 'nsrt', the
streams' 'pft '/'sfmt'): it waits for them before it uses the rate.

usage: python mk_audio441.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIOAudio2.cpp'
s = open(path, newline='').read()


def rep(old, new, count=1):
    global s
    assert s.count(old) == count, (s.count(old), old[:80])
    s = s.replace(old, new)


# exact host ticks for a frame count at a rate
rep('''static uint64_t
a2abs(uint64_t frames)
{
	uint64_t t;
	nanoseconds_to_absolutetime(frames * 1000000000ULL / A2Rate, &t);
	return t;
}''', '''static uint64_t
a2abs(uint64_t frames, uint32_t hz = A2Rate, uint32_t slow = 0)
{
	/* lavender (mk_audio441.py): exact host ticks (frames x 1e9 / hz, slower by `slow` ppm), no truncated nanoseconds */
	static mach_timebase_info_data_t tb;
	if (tb.denom == 0) {
		clock_timebase_info(&tb);
	}
	unsigned __int128 v = (unsigned __int128)frames * 1000000000ULL * tb.denom * (1000000ULL + slow);
	return (uint64_t)(v / ((unsigned __int128)hz * tb.numer * 1000000ULL));
}

static uint32_t a2_slow_ppm = 20;       /* lv_a2_slow_ppm: the 44.1 kHz clock's margin (mk_audio441.py) */''')

# formats with a rate; the Codec streams list 44100 too
rep('''static OSDictionary *
a2format(uint32_t ch)
{
	OSDictionary *f = OSDictionary::withCapacity(8);
	if (f != NULL) {
		a2num(f, "sample rate", (uint64_t)a2fixed(A2Rate), 64);''', '''static OSDictionary *
a2format(uint32_t ch, uint32_t hz = A2Rate)
{
	OSDictionary *f = OSDictionary::withCapacity(8);
	if (f != NULL) {
		a2num(f, "sample rate", (uint64_t)a2fixed(hz), 64);''')
rep('''static OSArray *
a2streams(uint32_t ch, uint32_t terminal, uint32_t sid = A2Stream)
{
	OSDictionary *st = OSDictionary::withCapacity(8), *cur = a2format(ch), *rng = a2format(ch);
	OSArray *av = OSArray::withCapacity(1), *list = OSArray::withCapacity(1);
	if (st != NULL && cur != NULL && rng != NULL && av != NULL && list != NULL) {
		a2num(rng, "min sample rate", (uint64_t)a2fixed(A2Rate), 64);
		a2num(rng, "max sample rate", (uint64_t)a2fixed(A2Rate), 64);
		av->setObject(rng);''', '''static OSArray *
a2streams(uint32_t ch, uint32_t terminal, uint32_t sid = A2Stream, uint32_t hz = A2Rate, bool r441 = false)
{
	OSDictionary *st = OSDictionary::withCapacity(8), *cur = a2format(ch, hz), *rng = a2format(ch);
	OSArray *av = OSArray::withCapacity(2), *list = OSArray::withCapacity(1);
	if (st != NULL && cur != NULL && rng != NULL && av != NULL && list != NULL) {
		if (r441) {                     /* lavender (mk_audio441.py): 44.1 kHz first, as D22's codec lists it */
			OSDictionary *r = a2format(ch, 44100);
			if (r != NULL) {
				a2num(r, "min sample rate", (uint64_t)a2fixed(44100), 64);
				a2num(r, "max sample rate", (uint64_t)a2fixed(44100), 64);
				av->setObject(r);
				r->release();
			}
		}
		a2num(rng, "min sample rate", (uint64_t)a2fixed(A2Rate), 64);
		a2num(rng, "max sample rate", (uint64_t)a2fixed(A2Rate), 64);
		av->setObject(rng);''')

# notify: a second payload word (a 64-bit value, low word first)
rep('''	void notify(uint32_t object, uint32_t type, uint32_t value);''', '''	void notify(uint32_t object, uint32_t type, uint32_t value, uint32_t hi = 0);''')
rep('''IOAudio2Device::notify(uint32_t object, uint32_t type, uint32_t value)''', '''IOAudio2Device::notify(uint32_t object, uint32_t type, uint32_t value, uint32_t hi)''')
rep('''	m.payload[0] = value;''', '''	m.payload[0] = value;
	m.payload[1] = hi;              /* lavender (mk_audio441.py) */''')
rep('''	LOG("%s: notification %c%c%c%c object %u value %u -> %#x", uid, type >> 24, type >> 16 & 0xFF, type >> 8 & 0xFF,
	    type & 0xFF, object, value, r);''', '''	LOG("%s: notification %c%c%c%c object %u value %u (high word %u) -> %#x", uid, type >> 24, type >> 16 & 0xFF,
	    type >> 8 & 0xFF, type & 0xFF, object, value, hi, r);''')

# device members
rep('''	void notify(uint32_t object, uint32_t type, uint32_t value, uint32_t hi = 0);
	const char *uid;''', '''	void notify(uint32_t object, uint32_t type, uint32_t value, uint32_t hi = 0);
	uint32_t rate;                  /* lavender (mk_audio441.py): A2Rate, or 44100 on the Codec device */
	uint32_t slow;                  /* ppm the device clock runs below nominal (44.1 kHz: a2_slow_ppm) */
	uint64_t rsPh, rsPh2;           /* resampler phases (32.32): microphone 48k -> rate, output rate -> 48k */
	int16_t rsS0, rsO0[2];          /* the last source sample(s) */
	void micPull(int16_t *dst, uint32_t m);
	void cdcPlay(const int16_t *in, uint32_t m);
	IOReturn setRate(uint32_t hz);
	void rateChanged(uint32_t hz);
	const char *uid;''')
rep('''	isInput = input;
	uid = u;
	hog = -1;''', '''	isInput = input;
	uid = u;
	hog = -1;
	rate = A2Rate;                  /* (mk_audio441.py) */
	slow = 0;''')

# publish: current rate, Codec streams with 44.1k
rep('''	a2num(e, "sample rate", (uint64_t)a2fixed(A2Rate), 64);
	a2num(e, "exclusive access owner", (uint32_t)hog);''', '''	a2num(e, "sample rate", (uint64_t)a2fixed(rate), 64);
	a2num(e, "exclusive access owner", (uint32_t)hog);''')
rep('''	OSArray *a = a2streams(channels(), isInput ? A2Micr : A2Spkr);''',
    '''	OSArray *a = a2streams(channels(), isInput ? A2Micr : A2Spkr, A2Stream, rate, mic);''')
rep('''		OSArray *o = a2streams(2, 0x7273706b /* 'rspk' */, A2Stream + 1);''',
    '''		OSArray *o = a2streams(2, 0x7273706b /* 'rspk' */, A2Stream + 1, rate, mic);''')

# start: resampler state
rep('''		startTime = mach_absolute_time();
		A2Status *s = status();
		s->sampleTime = 0;''', '''		startTime = mach_absolute_time();
		rsPh = rsPh2 = 0;               /* (mk_audio441.py) */
		rsS0 = rsO0[0] = rsO0[1] = 0;
		A2Status *s = status();
		s->sampleTime = 0;''')

# engine: timing at the device rate
rep('''		uint64_t deadline = startTime + a2abs(done + A2Period);
		if (mach_absolute_time() > deadline + a2abs(A2Period)) {''', '''		uint64_t deadline = startTime + a2abs(done + A2Period, rate, slow);
		if (mach_absolute_time() > deadline + a2abs(A2Period, rate, slow)) {''')
rep('''			s->hostTime = startTime + a2abs(wrap);''', '''			s->hostTime = startTime + a2abs(wrap, rate, slow);''')
rep('''			lv_mic_pull(at, first);
			if (rest != 0) {
				lv_mic_pull(buf, rest);
			}''', '''			micPull(at, first);             /* (mk_audio441.py) at the device rate */
			if (rest != 0) {
				micPull(buf, rest);
			}''')
rep('''				lv_cdc_play(operiod, A2Period);         /* mk_codecplay.py: dropped unless a Codec route plays */''',
    '''				cdcPlay(operiod, A2Period);             /* mk_codecplay.py: dropped unless a Codec route plays */''')
rep('''		if ((!isInput || mic) && mach_absolute_time() - lastlog > a2abs(A2Rate)) {''',
    '''		if ((!isInput || mic) && mach_absolute_time() - lastlog > a2abs(rate, rate)) {''')

# selector 3: the HAL's ack of a 'conf'
rep('''	case 3:
		return kIOReturnSuccess;
	case 4: {''', '''	case 3:
		LOG("%s: config change acked (rate %u Hz)", dev->uid, dev->rate);      /* (mk_audio441.py) */
		return kIOReturnSuccess;
	case 4: {''')

# selector 4: set the nominal rate
rep('''	case 4: {
		int64_t r = 0;
		if (a->structureInputSize == sizeof(r)) {
			memcpy(&r, a->structureInput, sizeof(r));
		}
		return r == a2fixed(A2Rate) ? kIOReturnSuccess : kIOReturnUnsupported;
	}''', '''	case 4: {
		int64_t r = 0;
		if (a->structureInputSize == sizeof(r)) {
			memcpy(&r, a->structureInput, sizeof(r));
		}
		/* lavender (mk_audio441.py): 48 kHz everywhere, 44.1 kHz on the Codec device */
		uint32_t hz = r == a2fixed(A2Rate) ? A2Rate : (r == a2fixed(44100) && dev->mic) ? 44100 : 0;
		if (hz == 0) {
			return kIOReturnUnsupported;
		}
		IOReturn sr = dev->setRate(hz);
		if (sr == kIOReturnSuccess) {
			dev->publish(this);
		}
		return sr;
	}''')

# the new methods, before startIO
rep('''IOReturn
IOAudio2Device::startIO()
{''', '''/* lavender (mk_audio441.py): a new nominal rate; a running engine restarts at it */
IOReturn
IOAudio2Device::setRate(uint32_t hz)
{
	PE_parse_boot_argn("lv_a2_slow_ppm", &a2_slow_ppm, sizeof(a2_slow_ppm));
	IOLockLock(lock);
	bool was = running, same = rate == hz;
	IOLockUnlock(lock);
	if (same) {
		rateChanged(hz);                /* the HAL waits for it even when the rate stays */
		return kIOReturnSuccess;
	}
	if (was) {
		stopIO();
	}
	IOLockLock(lock);
	rate = hz;
	slow = hz == A2Rate ? 0 : a2_slow_ppm;
	IOLockUnlock(lock);
	publish(this);
	LOG("%s: sample rate %u Hz, clock %u ppm slow%s", uid, hz, slow, was ? " (engine restarted)" : "");
	IOReturn r = was ? startIO() : kIOReturnSuccess;
	rateChanged(hz);
	return r;
}

/* the HAL waits for the nominal rate's property-changed notification before it takes a rate (it times out after
 * 2 s and fails the set otherwise), also when the rate stays */
void
IOAudio2Device::rateChanged(uint32_t hz)
{
	/* 'prop' notifications (docs/IOAUDIO2-ABI.md section 4): object 0 = the device, payload = the property address */
	const uint32_t prop = 0x70726f70, glob = 0x676c6f62;
	/* 'conf': the HAL re-reads the streams (their formats) from the registry and acks with selector 3 */
	notify(0, 0x636f6e66 /* 'conf' */, hz);
	notify(0, prop, 0x6e737274 /* 'nsrt' */, glob);
	notify(A2Stream, prop, 0x70667420 /* 'pft ' */, glob);
	notify(A2Stream, prop, 0x73666d74 /* 'sfmt' */, glob);
	if (duplex) {
		notify(A2Stream + 1, prop, 0x70667420, glob);
		notify(A2Stream + 1, prop, 0x73666d74, glob);
	}
	(void)hz;
}

/* the microphone (48 kHz from the ADSP) at the device rate: linear, 48000/rate source samples a frame (more by the
 * clock's slow ppm, so the ADSP FIFO stays level while the engine runs at the slowed clock) */
void
IOAudio2Device::micPull(int16_t *dst, uint32_t m)
{
	if (rate == A2Rate) {
		lv_mic_pull(dst, m);
		return;
	}
	uint64_t step = (uint64_t)(((unsigned __int128)A2Rate << 32) * (1000000ULL + slow) / ((unsigned __int128)rate * 1000000ULL));
	int16_t src[(A2Period * 160) / 147 + 8];
	uint64_t end = rsPh + m * step;
	uint32_t need = (uint32_t)(end >> 32);
	if (need > (A2Period * 160) / 147 + 6) {
		need = (A2Period * 160) / 147 + 6;
	}
	src[0] = rsS0;
	lv_mic_pull(src + 1, need);
	for (uint32_t k = 0; k < m; k++) {
		uint64_t t = rsPh + k * step;
		uint32_t i = (uint32_t)(t >> 32);
		int64_t f = (int64_t)(t & 0xffffffffULL);
		dst[k] = (int16_t)(src[i] + (((int64_t)(src[i + 1] - src[i]) * f) >> 32));
	}
	rsPh = end & 0xffffffffULL;
	rsS0 = src[need];
}

/* the Codec output (stereo) at 48 kHz from the device rate: linear, rate/48000 source frames a 48 kHz frame (fewer by
 * the slow ppm: the engine hands frames at the slowed clock, the ADSP plays at the true one) */
void
IOAudio2Device::cdcPlay(const int16_t *in, uint32_t m)
{
	if (rate == A2Rate) {
		lv_cdc_play(in, m);
		return;
	}
	uint64_t step = (uint64_t)(((unsigned __int128)rate << 32) * 1000000ULL / ((unsigned __int128)A2Rate * (1000000ULL + slow)));
	int16_t out[((A2Period * 160) / 147 + 8) * 2];
	uint32_t o = 0;
	uint64_t t = rsPh2;
	while (o < (A2Period * 160) / 147 + 6) {
		t = rsPh2 + o * step;
		uint32_t i = (uint32_t)(t >> 32);
		if (i + 1 > m) {
			break;
		}
		int64_t f = (int64_t)(t & 0xffffffffULL);
		for (uint32_t c = 0; c < 2; c++) {
			int32_t a0 = i == 0 ? rsO0[c] : in[2 * (i - 1) + c], a1 = in[2 * i + c];
			out[2 * o + c] = (int16_t)(a0 + (((int64_t)(a1 - a0) * f) >> 32));
		}
		o++;
	}
	t = rsPh2 + o * step;
	rsPh2 = t >= ((uint64_t)m << 32) ? t - ((uint64_t)m << 32) : 0;
	rsO0[0] = in[2 * (m - 1)];
	rsO0[1] = in[2 * (m - 1) + 1];
	lv_cdc_play(out, o);
}

IOReturn
IOAudio2Device::startIO()
{''')
open(path, 'w', newline='').write(s)
