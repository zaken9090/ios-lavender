"""lavender Bluetooth: the receive poll's byte count, kept in step with the FIFO.

Trace (bt_debug=2, run btk): once rx_taken was 4 ahead, it stayed so for ever. A 7-byte event: the full word is read
(taken 8), the stale event says SNAP 7 -> "nothing left", the flushed partial word stays in the FIFO, the next poll
reads it as a full word (its padding goes up: the "stray byte 0x00" after every packet) and leaves taken at 4 again.
When a poll met the whole event at the stale bit (SNAP 7, taken 4 -> "3 left") the first word lost its fourth byte:
"04 0e 04 [01] 0c 20 00" - bluetoothd's "orphan event" and restart (reason 635).

At a stale event all the transfer's words are in the FIFO, so what is left must fill RXFS's word count: more than
4 * (words - 1) bytes, at most 4 * words. A count that says less is 4 or 8 behind and is put right.

usage: python mk_btrxsync.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()
old = '''		int32_t left = (int32_t)(snap - rx_taken);
'''
assert s.count(old) == 1
s = s.replace(old, '''		int32_t left = (int32_t)(snap - rx_taken);
		/* (mk_btrxsync.py) the words of the transfer are all in the FIFO now: the count has to fill them */
		int32_t fifo = (int32_t)(rd(uart, U_RXFS) & 0x7F);
		if (left <= 4 * (fifo - 1) || left > 4 * fifo) {
			static uint32_t resyncs;
			int32_t was = left;
			while (left <= 4 * (fifo - 1)) {
				left += 4;
			}
			if (left > 4 * fifo) {
				left = 4 * fifo;
			}
			if (resyncs++ < 10) {
				LOG("rx: count out of step: SNAP %u, taken %u, %d words in the FIFO: %d -> %d bytes", snap, rx_taken, fifo,
				    was, left);
			}
		}
''')
open(p, 'w', newline='\n').write(s)
print('ok')
