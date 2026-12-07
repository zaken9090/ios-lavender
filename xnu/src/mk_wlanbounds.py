"""lavender: the Wi-Fi driver answers RSSI_BOUNDS (Apple80211 request 106; patch 1309).

After a boot the phone did not join its known network by itself; it joined only when the network
was picked in Settings. CoreWiFi's auto-join asked wifid about the candidate and got "Below
minimum RSSI threshold" even at -44 dBm (with 1307's steady signal). wifid's minimum for
auto-join is the device's RSSI threshold, which it reads once with request 106 when the device
comes up ("Device RSSI bounds (%ld, %ld) with treshold (%ld)"; IO80211 turns the 16 bytes
{version 1, min, max, threshold} into RSSI_MIN, RSSI_MAX, RSSI_THRESHOLD). The driver refused
106, so wifid kept its placeholders (-19, 65, threshold 7): no signal was ever above +7 dBm.

Now 106 answers min -100, max -20 and threshold -80 dBm. Boot-arg lv_wlan_ajrssi=N: the
threshold is -N dBm (default 80); lv_wlan_ajrssi=0: 106 is refused again, as before.

usage: python mk_wlanbounds.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/redwood_apple80211.c'
s = open(path, newline='').read()
old = '''	case 337: {                             /* LQM_CONFIG, as wifid set it (mk_wlanlqm.py) */
		uint8_t config[sizeof(lqm_config)];
'''
new = '''	case 106: {                             /* RSSI_BOUNDS (mk_wlanbounds.py): wifid's auto-join minimum is the threshold */
		uint32_t aj = 80;
		(void)PE_parse_boot_argn("lv_wlan_ajrssi", &aj, sizeof(aj));
		struct {
			uint32_t version;
			int32_t min, max, threshold;
		} answer = { .version = 1, .min = -100, .max = -20, .threshold = -(int32_t)aj };

		return aj == 0 || aj > 100 ? EOPNOTSUPP : give(request, &answer, sizeof(answer));
	}
''' + old
assert s.count(old) == 1, s.count(old)
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('ok')
