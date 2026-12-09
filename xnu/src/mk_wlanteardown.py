"""lavender: a joined link ends without a restart of the WLAN firmware (patch 1336).

Ending a link that was up (the access point's deauth, a peer kickout, a leave or a new join) sent VDEV_DOWN,
PEER_DELETE, VDEV_STOP - and the WLAN firmware restarted 4-13 ms after the VDEV_DOWN, every time (runs dt2,
dt3, td1 with lv_wlan_deauth_test; with no command at all it lived until the next VDEV_START, run td9). The
order is now the one of qcacld: VDEV_STOP, PEER_DELETE, VDEV_DOWN. The firmware stays up, VDEV_STOPPED comes
12 ms later, and the phone is joined again 6 s after a deauth (runs td3, tdx321, tdx39291; waits between the
commands made no difference).

usage: python mk_wlanteardown.py XNU_TREE   (after mk_wlanrecover.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()

old = '''	if (s_state >= S_START) {
		if (s_state >= S_4WAY) {
			w_vdev_simple(CMD_VDEV_DOWN, TAG_VDEV_DOWN);
		}
		if (s_state >= S_AUTH) {
			w_peer(CMD_PEER_DELETE, TAG_PEER_DELETE, false);
		}
		w_vdev_simple(CMD_VDEV_STOP, TAG_VDEV_STOP);
	}
'''
new = '''	if (s_state >= S_START) {
		/* lavender (mk_wlanteardown.py): stop first; VDEV_DOWN first restarted the firmware */
		w_vdev_simple(CMD_VDEV_STOP, TAG_VDEV_STOP);
		if (s_state >= S_AUTH) {
			w_peer(CMD_PEER_DELETE, TAG_PEER_DELETE, false);
		}
		if (s_state >= S_4WAY) {
			w_vdev_simple(CMD_VDEV_DOWN, TAG_VDEV_DOWN);
		}
	}
'''
assert s.count(old) == 1
s = s.replace(old, new)
open(path, 'w', newline='\n').write(s)
print('mk_wlanteardown: ok')
