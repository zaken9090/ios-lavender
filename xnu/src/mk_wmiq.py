"""lavender: the Wi-Fi command queue no longer drops the power-save switch of a join (patch 1332).

WMI commands that find no HTC credit wait in a queue of 6. A join sends a burst (peer, keys, rates), and
the five power-save commands that patch 1268 adds at its end met a full queue: in all 198 logs kept since
then the line reads "Wi-Fi power save on, 200 ms inactivity: NOT sent" after "htc: wmi queue full, message
dropped". A joined station therefore never slept between beacons. The queue now holds 32 commands (65 KB),
and a drop names the command.

usage: python mk_wmiq.py XNU_TREE   (after mk_venusreconf.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/TopazModem.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('#define WMIQ_LEN 6\n', '#define WMIQ_LEN 32                 /* lavender (mk_wmiq.py): was 6, a join overflowed it */\n')
sub('''		LOG("htc: wmi queue full, message dropped");''',
    '''		uint32_t id = 0;
		memcpy(&id, data, MIN(len, 4u));
		LOG("htc: wmi queue full, command %#x dropped", id & 0xFFFFFF);''')
open(path, 'w', newline='\n').write(s)
print('mk_wmiq: ok')
