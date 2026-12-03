"""lavender Bluetooth: the idle mark of the receive poll is set only when the line has really gone idle with nothing
to flush - an empty FIFO, no bytes of a part word, three polls running.

Run bu4 (1241): "SNAP 43, taken 72 (idle at 72)" - the mark followed every poll that found no words, also those
between a packet's full words and its stale event (the last bytes still in the receiver), and so always equalled
rx_taken. The count restarts only when the line stands idle past the stale timeout (3.2 ms) with whole words read.

usage: python mk_btrxmark2.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()
old = '''	if (words == 0) {
		rx_mark = rx_taken;
	}
'''
assert s.count(old) == 1
s = s.replace(old, '''	static uint32_t idle_polls;
	if (words != 0 || ((rxfs >> 7) & 7) != 0) {
		idle_polls = 0;
	} else if (++idle_polls == 3) {         /* past the stale timeout, nothing to flush: SNAP counts from here */
		rx_mark = rx_taken;
	}
''')
open(p, 'w', newline='\n').write(s)
print('ok')
