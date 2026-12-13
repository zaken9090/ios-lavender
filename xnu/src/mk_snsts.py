r"""lavender: sensor sample times (patch 1411).

SMGR's BUFFERING indications carry several samples at once (FirstSampleTimestamp + a TimeStampOffset per sample,
DSPS ticks of 32768 Hz), but every sample was stamped with the time the indication arrived: a batch of gyro
samples reached iOS with one and the same time. locationd's sensor fusion then saw a broken gyro: it switched the
gyro 1 Hz <-> 200 Hz every ~460 ms for a few seconds and gave up, so CoreMotion device motion (what the camera's
BWMotionAttachmentsNode takes for video stabilisation and Live Photo movies) never came.

Now each sample gets its own host time: the last sample of an indication is "now", the earlier ones are put back
by their DSPS distance (19.2 MHz host ticks per 32768 Hz tick), never before the kind's previous sample. The rate
limit asked of SMGR is lv_sns_maxhz (default 100, as before; locationd asks the gyro for 200).

usage: python mk_snsts.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, old[:80], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('iokit/Kernel/arm/TopazAudio.cpp', [
    ('''extern "C" void lv_sns_sample(unsigned kind, int32_t x, int32_t y, int32_t z);    /* SweetHID.cpp */''',
     '''extern "C" void lv_sns_sample(unsigned kind, int32_t x, int32_t y, int32_t z, uint64_t ts);       /* SweetHID.cpp */
static uint32_t sns_max_hz = 100;       /* lavender (mk_snsts.py): lv_sns_maxhz */
static uint64_t sns_last_ts[5];         /* (mk_snsts.py) per kind: no sample before the previous one */'''),
    ('''	return k >= 3 ? sns_lp_hz : MIN(sns_want_hz[k], 100u);''',
     '''	return k >= 3 ? sns_lp_hz : MIN(sns_want_hz[k], sns_max_hz);'''),
    ('''static void
sns_item(uint8_t sid, uint8_t dt, const uint8_t *data)
{''', '''static void
sns_item(uint8_t sid, uint8_t dt, const uint8_t *data, uint64_t ts)
{'''),
    ('''		lv_sns_sample(k, x, y, z);''', '''		if (ts <= sns_last_ts[k]) {
			ts = sns_last_ts[k] + 1;            /* (mk_snsts.py) */
		}
		sns_last_ts[k] = ts;
		lv_sns_sample(k, x, y, z, ts);'''),
    ('''			sns_item(v[1 + i * isz], v[2 + i * isz], v + 3 + i * isz);''',
     '''			sns_item(v[1 + i * isz], v[2 + i * isz], v + 3 + i * isz, mach_absolute_time());'''),
    ('''		const uint8_t *e = ix + 1 + i * 12;
		for (uint32_t j = e[2]; j < (uint32_t)e[2] + e[3] && j < sm[0] && 1 + (j + 1) * 16 <= ls; j++) {
			sns_item(e[0], e[1], sm + 1 + j * 16);
		}''', '''		const uint8_t *e = ix + 1 + i * 12;
		/* lavender (mk_snsts.py): DSPS time of each sample (first + running offsets); the last one is now */
		uint32_t end = (uint32_t)e[2] + e[3], t = 0, last = 0;
		for (uint32_t j = e[2]; j < end && j < sm[0] && 1 + (j + 1) * 16 <= ls; j++) {
			last += j == e[2] ? 0 : *(const uint16_t *)(sm + 1 + j * 16 + 12);
		}
		uint64_t now = mach_absolute_time();
		for (uint32_t j = e[2]; j < end && j < sm[0] && 1 + (j + 1) * 16 <= ls; j++) {
			t += j == e[2] ? 0 : *(const uint16_t *)(sm + 1 + j * 16 + 12);
			uint64_t back = (uint64_t)(last - t) * 19200000ull / 32768ull;
			sns_item(e[0], e[1], sm + 1 + j * 16, now > back ? now - back : now);
		}'''),
    ('''	(void)PE_parse_boot_argn("lv_sns_alscal", &alscal, sizeof(alscal));''',
     '''	(void)PE_parse_boot_argn("lv_sns_alscal", &alscal, sizeof(alscal));
	(void)PE_parse_boot_argn("lv_sns_maxhz", &sns_max_hz, sizeof(sns_max_hz));        /* (mk_snsts.py) */'''),
])

patch('iokit/Kernel/arm/hid/SweetHID.cpp', [
    ('''extern "C" void
lv_sns_sample(unsigned kind, int32_t x, int32_t y, int32_t z)
{
	uint64_t ts = mach_absolute_time();''', '''extern "C" void
lv_sns_sample(unsigned kind, int32_t x, int32_t y, int32_t z, uint64_t ts)     /* (mk_snsts.py) ts: the sample's own time */
{'''),
])
print('mk_snsts: ok')
