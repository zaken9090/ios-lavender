"""lavender: a scanned network's signal only from frames heard on its own channel (patch 1307).

On 2.4 GHz the channels overlap: while the scan listens on channel 1, 3 or 4 it also hears the
beacons of a network on channel 2, some 40 dB weaker. The scan list took the signal of every
beacon and probe response, so the last one heard won: the home network next to the phone came
out at -44 dBm in one scan and -85 dBm in the next. wifid's auto-join then turned it down
("Below minimum RSSI threshold", it wants -80 or better) and the phone stayed off Wi-Fi after a
boot until the network was picked by hand in Settings.

Now, as cfg80211 does (signal_valid: the frame's receive channel is the network's channel), a
frame heard on another channel than the one in its DS parameter element sets the signal only if
the network has none from its own channel, or that one is older than 30 s. Boot-arg
lv_wlan_rssiany=1: every frame sets it, as before.

usage: python mk_wlanrssi.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	uint8_t bssid[6]; char ssid[33]; uint8_t chan; int8_t rssi; uint16_t seen;
''', '''	uint8_t bssid[6]; char ssid[33]; uint8_t chan; int8_t rssi; uint16_t seen;
	bool rssi_off; uint32_t rssi_ms;        /* lavender (mk_wlanrssi.py): rssi heard off the network's channel, when */
''')
sub('''	b->seen++;
	b->rssi = (int8_t)rssi;
	b->chan = (uint8_t)chan;''', '''	b->seen++;
	/* lavender (mk_wlanrssi.py): the signal from a frame heard on the network's own channel; one heard
	 * on an overlapping channel only while there is no such signal, or it is older than 30 s */
	static int rssiany = -1;
	if (rssiany < 0) {
		uint32_t v = 0;
		(void)PE_parse_boot_argn("lv_wlan_rssiany", &v, sizeof(v));
		rssiany = v != 0;
	}
	uint32_t mhz = chan == 14 ? 2484 : chan < 14 ? 2407 + 5 * chan : 5000 + 5 * chan;
	bool onchan = hdr[0] == chan || hdr[0] == mhz || rssiany;     /* the receive channel: a number (or MHz) */
	if (fresh || onchan || b->rssi_off || g_ms - b->rssi_ms > 30000) {
		b->rssi = (int8_t)rssi;
		b->rssi_off = !onchan;
		b->rssi_ms = g_ms;
	}
	b->chan = (uint8_t)chan;''')
open(path, 'w', newline='\n').write(s)
print('ok')
