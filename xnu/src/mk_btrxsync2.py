"""lavender Bluetooth: the receive count is only ever raised to the FIFO's words, not cut down to them.

Run btl: "SNAP 23, taken 0, 1 words in the FIFO: 23 -> 4 bytes" and then "packet stuck: 04 3e 14 ... have 21 need 23":
RXFS's word count can be behind the bytes SNAP has counted (words still on their way into the FIFO), so cutting the
count down to it lost the rest of an event. The count is raised when it is behind the words (mk_btrxsync.py); a count
ahead of them is the hardware's and stays.

usage: python mk_btrxsync2.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''		if (left <= 4 * (fifo - 1) || left > 4 * fifo) {
''', '''		if (left <= 4 * (fifo - 1)) {
''')
sub('''			if (left > 4 * fifo) {
				left = 4 * fifo;
			}
''', '')
open(p, 'w', newline='\n').write(s)
print('ok')
