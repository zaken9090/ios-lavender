r"""lavender: PEER_ASSOC's minimum MPDU start spacing as the access point asks (patch 1363).

The access point's HT Capabilities carry the minimum spacing it needs between the frames of an A-MPDU we send (A-MPDU
parameters bits 2-4: 0 none, 1-3 up to 1 us, 4 = 2 us, 5 = 4 us, 6 = 8 us, 7 = 16 us). mk_wlanht.py's table was one
step short for the upper half of the codes (2 / 4 / 8 / 16 us were sent to the firmware as 1 / 2 / 4 / 8): our
A-MPDUs could be packed tighter than the access point asked for. The table is ath10k_parse_mpdudensity()'s now;
the user's router asks for 4 us (the join line: "ampdu 65535/4 us", it was "/2").

usage: python mk_wlanspacing.py XNU_TREE   (after mk_wlanrxstat.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()
old = '''		static const uint8_t dens[8] = { 0, 1, 1, 1, 1, 2, 4, 8 };
'''
assert s.count(old) == 1
s = s.replace(old, '''		static const uint8_t dens[8] = { 0, 1, 1, 1, 2, 4, 8, 16 };   /* us (mk_wlanspacing.py: ath10k_parse_mpdudensity) */
''')
open(path, 'w', newline='').write(s)
print('mk_wlanspacing: the A-MPDU spacing table')
