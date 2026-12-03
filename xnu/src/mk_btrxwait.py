"""lavender Bluetooth: a stale count longer than the FIFO's words waits for the words instead of being cut.

Run bu5: "SNAP 13, taken 8, 1 words in the FIFO: 5 -> 1 bytes" during the firmware download, then "firmware: FAILED":
the count was right (rx_taken is only ever too large, never too small), the second word had not reached the FIFO
yet; four bytes of the answer were dropped. The full words that are there are taken and the stale event is left
standing for the next poll; after three polls with nothing more the count is made from the FIFO as before. The
"out of step" line is printed only for that last resort, not when the idle mark gave the count.

usage: python mk_btrxwait.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''		if (!BT_FITS(left)) {
			static uint32_t resyncs;
			int32_t was = left;
			left = (int32_t)(snap - (rx_taken - rx_mark));
			if (!BT_FITS(left)) {
				left = fifo > 0 ? 4 * (fifo - 1) + (int32_t)((snap & 3) ? (snap & 3) : 4) : 0;
			}
			if (was != left && resyncs++ < 10) {
				LOG("rx: count out of step: SNAP %u, taken %u (idle at %u), %d words in the FIFO: %d -> %d bytes", snap,
				    rx_taken, rx_mark, fifo, was, left);
			}
		}
''', '''		static uint32_t rx_waits;
		if (left > 4 * fifo && ((uint32_t)left & 3) == (snap & 3) && rx_waits < 3) {
			/* (mk_btrxwait.py) words still on their way into the FIFO: the full ones now, the event stays */
			rx_waits++;
			for (; fifo > 0; fifo--) {
				uint32_t w = rd(uart, U_RF);
				for (int i = 0; i < 4; i++) {
					rx_push((uint8_t)(w >> (8 * i)));
				}
				rx_taken += 4;
			}
			return;
		}
		rx_waits = 0;
		if (!BT_FITS(left)) {
			int32_t was = left;
			left = (int32_t)(snap - (rx_taken - rx_mark));
			if (!BT_FITS(left)) {
				static uint32_t resyncs;
				left = fifo > 0 ? 4 * (fifo - 1) + (int32_t)((snap & 3) ? (snap & 3) : 4) : 0;
				if (resyncs++ < 10) {
					LOG("rx: count out of step: SNAP %u, taken %u (idle at %u), %d words in the FIFO: %d -> %d bytes",
					    snap, rx_taken, rx_mark, fifo, was, left);
				}
			}
		}
''')
open(p, 'w', newline='\n').write(s)
print('ok')
