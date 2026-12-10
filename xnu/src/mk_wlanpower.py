r"""lavender: Wi-Fi off in Settings really leaves the network (patch 1370).

The user's report (2026-12-10, twice): Wi-Fi switched off in Settings, also by Airplane Mode - the icon stays and
the internet goes on working. In the log wifid sets APPLE80211_IOC_POWER off and gets "answered"; the station
layer tells iOS "the link is down, power is off" - but topaz_sta.c's sta_power() did nothing ("the radio stays
up with the modem"): the radio stayed joined, en0 kept its link and its addresses, packets went on.

Now power off leaves the network (the same call as "leave": the firmware is told, the link goes down); scans and
joins are already refused while the power is off (redwood_sta.c), and power on joins the standing network again.
The radio itself stays up with the modem, as before.

Boot-arg lv_wlan_off=0: as before.

usage: python mk_wlanpower.py XNU_TREE   (after mk_gpuleakstat.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/bsd/dev/topaz_sta.c'
s = open(p, newline='').read()
old = '''sta_power(__unused bool on)
{
	return 0;                               /* the radio stays up with the modem */
}
'''
new = '''sta_power(bool on)
{
	/* lavender (mk_wlanpower.py): off leaves the network; the radio itself stays up with the modem (lv_wlan_off=0: no) */
	static int leave = -1;

	if (leave < 0) {
		uint32_t v = 1;

		PE_parse_boot_argn("lv_wlan_off", &v, sizeof(v));
		leave = v != 0;
	}
	if (!on && leave && topaz_wlan_joined()) {
		int error = topaz_wlan_leave();

		printf("topaz wifi: power off: leave -> %d''' + chr(92) + '''n", error);
	}
	return 0;
}
'''
assert s.count(old) == 1
s = s.replace(old, new)
if 'pexpert/pexpert.h' not in s:
    i = s.index('#include')
    s = s[:i] + '#include <pexpert/pexpert.h>\n' + s[i:]
open(p, 'w', newline='').write(s)
print('ok')
