r"""lavender: the Codec input has one channel per chosen data source (patch 1436).

After 1435 the HAL's data source set went through, but every boot still waited 2 s in mediaserverd: VirtualAudio's
SubPortPolicy, when the number of active sub-ports changes ('imic' -> 'smic' + 'fmic'), waits for the input stream's
format to show that many channels ("timed out waiting 2000 milliseconds for property data to be updated for property
[sfmt/glob/0] ... on id 35"). On the iPhone every active microphone is a channel of the input stream.

Now the Codec input stream has as many channels as chosen items (1..3), each fed from its microphone by the a2_src
table (0 the bottom one, ADC1; 1 the top one, ADC3; 'smic' and 'fmic' both sit at the top on this phone, so both
record the top microphone). TopazAudio's FIFO keeps both ADC channels of every frame; lv_mic_pull_ch() hands out any
mix of them. A new count republishes the streams and sends 'conf' + the stream 'prop's (as a rate change does), so the
HAL re-reads the format. The ring is allocated for the largest count once; the IO thread takes the count every period.

usage: python mk_micchans.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, edits):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in edits:
        assert s.count(old) == 1, (rel, s.count(old), old[:80])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch('iokit/Kernel/arm/TopazAudio.cpp', [
    ('''static int16_t mic_fifo[MIC_FIFO];''',
     '''static int16_t mic_fifo[MIC_FIFO * 2];                 /* lavender (mk_micchans.py): both ADC channels of a frame */'''),
    ('''				mic_fifo[mic_tail++ % MIC_FIFO] = x[2 * f + (mic_ch & 1)];''',
     '''				uint32_t at = mic_tail++ % MIC_FIFO;
				mic_fifo[2 * at] = x[2 * f];
				mic_fifo[2 * at + 1] = x[2 * f + 1];'''),
    ('''extern "C" void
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
		bzero(out, n * 2);''',
     '''/* lavender (mk_micchans.py): n frames of nch channels; channel c records the mic (map >> c) & 1 (0 bottom, 1 top) */
extern "C" void
lv_mic_pull_ch(int16_t *out, uint32_t n, uint32_t nch, uint32_t map)
{
	if (mic_ch_forced) {
		map = (mic_ch & 1) ? 0xffu : 0;         /* lv_mic_ch: every channel records that mic */
	}
	if (mic_lock == NULL || !mic_live) {
		bzero(out, n * nch * 2);
		return;
	}
	IOLockLock(mic_lock);
	uint32_t fill = mic_tail - mic_head;
	if (!mic_flowing && fill >= MIC_PRIME) {
		mic_flowing = true;
	}
	if (mic_flowing && fill >= n) {
		for (uint32_t i = 0; i < n; i++) {
			uint32_t at = mic_head++ % MIC_FIFO;
			for (uint32_t c = 0; c < nch; c++) {
				out[i * nch + c] = mic_fifo[2 * at + ((map >> c) & 1)];
			}
		}
		mic_pulled += n;
	} else {
		bzero(out, n * nch * 2);'''),
    ('''/* iOS's data source on "Codec": 0 the bottom mic, 1 the top one */''',
     '''extern "C" void lv_mic_pull_ch(int16_t *out, uint32_t n, uint32_t nch, uint32_t map);

/* the mono stream: the mic iOS chose last */
extern "C" void
lv_mic_pull(int16_t *out, uint32_t n)
{
	lv_mic_pull_ch(out, n, 1, mic_ch & 1);
}

/* iOS's data source on "Codec": 0 the bottom mic, 1 the top one */'''),
])

patch('iokit/Kernel/arm/LavenderIOAudio2.cpp', [
    ('''extern "C" void lv_mic_select(uint32_t ch);''',
     '''extern "C" void lv_mic_select(uint32_t ch);
extern "C" void lv_mic_pull_ch(int16_t *out, uint32_t n, uint32_t nch, uint32_t map);       /* (mk_micchans.py) */'''),
    ('''	uint32_t srcMask;               /* lavender (mk_audiosrc.py): the chosen items, a bit per a2_src entry */''',
     '''	uint32_t srcMask;               /* lavender (mk_audiosrc.py): the chosen items, a bit per a2_src entry */
	uint32_t inCh, inMap;           /* lavender (mk_micchans.py): the Codec input's channels (one a chosen item) and their mics */
	bool srcChannels();'''),
    ('''	int16_t rsS0, rsO0[2];          /* the last source sample(s) */''',
     '''	int16_t rsS0[3], rsO0[2];       /* the last source sample(s) (microphone: one a channel, mk_micchans.py) */'''),
    ('''	uint32_t channels() const { return isInput || haptic ? 1 : 2; }''',
     '''	uint32_t channels() const { return isInput ? (mic && inCh != 0 ? inCh : 1) : haptic ? 1 : 2; }'''),
    ('''	ring = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task, o, A2Ring * 2 * channels(), page_size);''',
     '''	/* (mk_micchans.py) the microphone's ring holds the most channels it can get */
	ring = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task, o, A2Ring * 2 * (mic ? 3 : channels()), page_size);'''),
    ('''void
IOAudio2Device::micPull(int16_t *dst, uint32_t m)
{
	if (rate == A2Rate) {
		lv_mic_pull(dst, m);
		return;
	}
	uint64_t step = (uint64_t)(((uint64_t)A2Rate << 32) / rate);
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
}''',
     '''void
IOAudio2Device::micPull(int16_t *dst, uint32_t m)
{
	const uint32_t nch = channels(), map = inCh != 0 ? inMap : (source != 0 && source != A2_IMIC);    /* (mk_micchans.py) */
	if (rate == A2Rate) {
		lv_mic_pull_ch(dst, m, nch, map);
		return;
	}
	uint64_t step = (uint64_t)(((uint64_t)A2Rate << 32) / rate);
	int16_t src[((A2Period * 160) / 147 + 8) * 3];
	uint64_t end = rsPh + m * step;
	uint32_t need = (uint32_t)(end >> 32);
	if (need > (A2Period * 160) / 147 + 6) {
		need = (A2Period * 160) / 147 + 6;
	}
	for (uint32_t c = 0; c < nch; c++) {
		src[c] = rsS0[c];
	}
	lv_mic_pull_ch(src + nch, need, nch, map);
	for (uint32_t k = 0; k < m; k++) {
		uint64_t t = rsPh + k * step;
		uint32_t i = (uint32_t)(t >> 32);
		int64_t f = (int64_t)(t & 0xffffffffULL);
		for (uint32_t c = 0; c < nch; c++) {
			int16_t a = src[i * nch + c], b = src[(i + 1) * nch + c];
			dst[k * nch + c] = (int16_t)(a + (((int64_t)(b - a) * f) >> 32));
		}
	}
	rsPh = end & 0xffffffffULL;
	for (uint32_t c = 0; c < nch; c++) {
		rsS0[c] = src[need * nch + c];
	}
}

/* lavender (mk_micchans.py): one input channel a chosen data source, from its mic; true when the count changed */
bool
IOAudio2Device::srcChannels()
{
	uint32_t n = 0, map = 0;
	for (unsigned i = 0; i < sizeof(a2_src) / sizeof(a2_src[0]); i++) {
		if ((srcMask >> i) & 1) {
			map |= (a2_src[i].ch & 1) << n;
			n++;
		}
	}
	if (n == 0) {
		return false;
	}
	uint32_t was = channels();
	inMap = map;
	inCh = n;
	if (n != was) {
		LOG("%s: the input has %u channel%s now (mics %#x)", uid, n, n == 1 ? "" : "s", map);
	}
	return n != was;
}'''),
    ('''		rsS0 = rsO0[0] = rsO0[1] = 0;''',
     '''		rsS0[0] = rsS0[1] = rsS0[2] = rsO0[0] = rsO0[1] = 0;'''),
    ('''	const uint32_t ch = channels();
	uint64_t done = 0, late = 0, lastlog = mach_absolute_time();''',
     '''	uint32_t ch = channels();
	uint64_t done = 0, late = 0, lastlog = mach_absolute_time();'''),
    ('''		int16_t *at = buf + head * ch;''',
     '''		ch = channels();                /* (mk_micchans.py) the microphone's count follows the data sources */
		int16_t *at = buf + head * ch;'''),
    # the single set (selector 2)
    ('''				dev->srcMask = 1u << i;         /* lavender (mk_audiosrc.py) */
				dev->publish(dev);      /* the registry's control value: a multi-selector is re-read from the device */
				dev->publish(this);
				dev->notify(2, 0x6376616c /* 'cval' */, dev->source);
				dev->notify(0, 0x70726f70 /* 'prop' */, 0x73737263 /* 'ssrc' */, 0x696e7074 /* 'inpt' */);''',
     '''				dev->srcMask = 1u << i;         /* lavender (mk_audiosrc.py) */
				bool reconf = dev->srcChannels();       /* (mk_micchans.py) */
				dev->publish(dev);      /* the registry's control value: a multi-selector is re-read from the device */
				dev->publish(this);
				dev->notify(2, 0x6376616c /* 'cval' */, dev->source);
				dev->notify(0, 0x70726f70 /* 'prop' */, 0x73737263 /* 'ssrc' */, 0x696e7074 /* 'inpt' */);
				if (reconf) {
					dev->rateChanged(dev->rate);    /* 'conf': the HAL re-reads the stream's format */
				}'''),
    # the multi set (selector 8)
    ('''			dev->publish(dev);              /* the HAL re-reads a multi-selector's value from the device on 'cval' */
			dev->publish(this);
			dev->notify(2, 0x6376616c /* 'cval' */, first);
			dev->notify(0, 0x70726f70 /* 'prop' */, 0x73737263 /* 'ssrc' */, 0x696e7074 /* 'inpt' */);''',
     '''			bool reconf = dev->srcChannels();       /* (mk_micchans.py) */
			dev->publish(dev);              /* the HAL re-reads a multi-selector's value from the device on 'cval' */
			dev->publish(this);
			dev->notify(2, 0x6376616c /* 'cval' */, first);
			dev->notify(0, 0x70726f70 /* 'prop' */, 0x73737263 /* 'ssrc' */, 0x696e7074 /* 'inpt' */);
			if (reconf) {
				dev->rateChanged(dev->rate);    /* 'conf': the HAL re-reads the stream's format (SubPortPolicy waits for it) */
			}'''),
])
