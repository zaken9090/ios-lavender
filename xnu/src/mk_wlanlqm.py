"""lavender: Apple80211 link-quality (LQM) events, so the status bar shows Wi-Fi bars (patch 1302).

With a network joined the status-bar Wi-Fi icon had no bars, and wifid's log said "coalescedUndispatchedLQMEvent is
NULL" over and over: it waits for the driver's periodic link-quality event. From the iOS 16.7 disassembly
(IO80211 __eventRead -> __dispatchlqmChangedEvent, wifid __WiFiDeviceProcessRSSIEvent, SpringBoard
__WiFiDeviceLinkQualityChanged):
- the event is APPLE80211_M_RSSI_CHANGED (39); its data must be at least 0xB4 bytes or it is dropped;
- +0x00 u8 RSSI valid, +0x04 s32 RSSI dBm, +0x0B u8 SNR valid, +0x0C s16 SNR, +0x0E u8 noise valid, +0x10 s16
  noise, +0x14/0x18/0x1C s32 tx fail / retries / frames, +0x20/0x24 rx retries / frames, +0x40/0x44/0x48 s32 tx,
  tx fallback and rx rate;
- wifid adds SCALED_RSSI; SpringBoard shows clamp(ceil(scaled * 3), 1, 3) bars (-50 dBm: 3, -70: 2, -90: 1);
- wifid sets the interval with LQM_CONFIG (337): u32 ms at +4, 5000 by default (1000 in its rapid mode).

Now: while joined, the event goes out at once on link up and then every LQM interval (thread call), with the
station's RSSI, noise -lv_wlan_noise (95), SNR, the rate lv_wlan_rate (72) and the data counters. LQM_CONFIG set
keeps what wifid sent (the interval from +4, 500..60000 ms) and get gives it back. Boot-args: lv_wlan_lqm (default 1;
0 = no events, as before), lv_wlan_lqm_ms (0 = wifid's interval).

usage: python mk_wlanlqm.py XNU_TREE   (after mk_wlancc.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


A = f'{tree}/bsd/dev/redwood_apple80211.c'

patch(A, '''#include <kern/locks.h>''', '''#include <kern/locks.h>
#include <kern/clock.h>
#include <kern/thread_call.h>''')

patch(A, '''static void post(uint32_t code, const void *data, uint32_t length);''', '''static void post(uint32_t code, const void *data, uint32_t length);

/* ---- link quality (mk_wlanlqm.py): APPLE80211_M_RSSI_CHANGED while joined ---- */
static thread_call_t lqm_call;
static uint32_t lqm_ms = 5000, lqm_said;
static uint8_t lqm_config[64];                  /* LQM_CONFIG (337) as wifid set it */
static int lqm_mode = -1, lqm_forced_ms;

static bool
lqm_on(void)
{
	if (lqm_mode < 0) {
		lqm_mode = 1;
		(void)PE_parse_boot_argn("lv_wlan_lqm", &lqm_mode, sizeof(lqm_mode));
		(void)PE_parse_boot_argn("lv_wlan_lqm_ms", &lqm_forced_ms, sizeof(lqm_forced_ms));
	}
	return lqm_mode != 0;
}

static void
lqm_arm(void)
{
	uint64_t deadline;
	uint32_t ms = lqm_forced_ms > 0 ? (uint32_t)lqm_forced_ms : lqm_ms;

	clock_interval_to_deadline(ms, NSEC_PER_MSEC, &deadline);
	thread_call_enter_delayed(lqm_call, deadline);
}

static void
lqm_tick(thread_call_param_t p0 __unused, thread_call_param_t p1 __unused)
{
	struct redwood_sta_state *state = kalloc_data(sizeof(*state), Z_WAITOK | Z_ZERO);
	uint8_t *d = kalloc_data(0xB4, Z_WAITOK | Z_ZERO);
	int32_t noise = 95, rate = 72, rssi, v;
	int16_t s16;

	if (state == NULL || d == NULL) {
		goto out;
	}
	redwood_sta_state(state);
	if (state->phase != REDWOOD_STA_JOINED) {
		goto out;                               /* not joined: stop until the next link up */
	}
	(void)PE_parse_boot_argn("lv_wlan_noise", &noise, sizeof(noise));
	(void)PE_parse_boot_argn("lv_wlan_rate", &rate, sizeof(rate));
	rssi = state->bss.rssi;
	d[0x00] = 1;
	memcpy(d + 0x04, &rssi, 4);
	d[0x0B] = 1;
	s16 = (int16_t)(rssi + noise);
	memcpy(d + 0x0C, &s16, 2);
	d[0x0E] = 1;
	s16 = (int16_t)-noise;
	memcpy(d + 0x10, &s16, 2);
	memcpy(d + 0x40, &rate, 4);
	memcpy(d + 0x44, &rate, 4);
	memcpy(d + 0x48, &rate, 4);
	v = 0;
	memcpy(d + 0x14, &v, 4);
	if (lqm_said < 3) {
		lqm_said++;
		printf("apple80211: link quality: rssi %d dBm, snr %d, every %u ms\\n", rssi, rssi + noise,
		    lqm_forced_ms > 0 ? (uint32_t)lqm_forced_ms : lqm_ms);
	}
	post(39, d, 0xB4);                              /* APPLE80211_M_RSSI_CHANGED */
	lqm_arm();
out:
	if (state != NULL) {
		kfree_data(state, sizeof(*state));
	}
	if (d != NULL) {
		kfree_data(d, 0xB4);
	}
}''')

# start on link up
patch(A, '''		post(EVENT_SSID_CHANGED, NULL, 0);
		post(EVENT_BSSID_CHANGED, NULL, 0);
		post(EVENT_LINK_CHANGED, &link, sizeof(link));''', '''		post(EVENT_SSID_CHANGED, NULL, 0);
		post(EVENT_BSSID_CHANGED, NULL, 0);
		post(EVENT_LINK_CHANGED, &link, sizeof(link));
		if (status == 1 && lqm_on()) {          /* link quality from now on (mk_wlanlqm.py) */
			if (lqm_call == NULL) {
				lqm_call = thread_call_allocate(lqm_tick, NULL);
			}
			if (lqm_call != NULL) {
				thread_call_cancel(lqm_call);
				thread_call_enter(lqm_call);
			}
		}''')

# LQM_CONFIG get
patch(A, '''	case 51: {                              /* the country, as set (mk_wlancc.py) */''', '''	case 337: {                             /* LQM_CONFIG, as wifid set it (mk_wlanlqm.py) */
		uint8_t config[sizeof(lqm_config)];

		lck_mtx_lock(&apple80211_lock);
		memcpy(config, lqm_config, sizeof(config));
		lck_mtx_unlock(&apple80211_lock);
		if (config[0] == 0 && config[4] == 0 && config[5] == 0) {
			uint32_t one = 1;
			memcpy(config, &one, 4);
			memcpy(config + 4, &lqm_ms, 4);
		}
		return give(request, config, sizeof(config));
	}
	case 51: {                              /* the country, as set (mk_wlancc.py) */''')

# LQM_CONFIG set
patch(A, '''	case 51: {                              /* the country (mk_wlancc.py): kept, the firmware keeps its own */''', '''	case 337: {                             /* LQM_CONFIG (mk_wlanlqm.py): the event interval, ms at +4 */
		uint8_t asked[sizeof(lqm_config)] = {};
		size_t n = request->req_len < sizeof(asked) ? request->req_len : sizeof(asked);
		uint32_t ms;
		int error;

		if (n < 8 || (error = copyin(request->req_data, asked, n)) != 0) {
			return n < 8 ? EINVAL : error;
		}
		memcpy(&ms, asked + 4, 4);
		lck_mtx_lock(&apple80211_lock);
		memcpy(lqm_config, asked, n);
		if (ms >= 500 && ms <= 60000) {
			lqm_ms = ms;
		}
		lck_mtx_unlock(&apple80211_lock);
		snprintf(said, said_size, " (link quality every %u ms)", ms);
		return 0;
	}
	case 51: {                              /* the country (mk_wlancc.py): kept, the firmware keeps its own */''')
print('ok')
