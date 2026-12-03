"""lavender Bluetooth: what is left of a transfer at its stale event, from the FIFO and SNAP modulo 4.

Runs btl / btu: rx_taken and SNAP differ by whole words (32, 12, 1000 bytes: a stale event taken late, words read
before it), never by a part of one - in every line of the trace the bytes of the last, flushed word were SNAP mod 4
(0: all four). 1236 raised a short count to the FIFO's words but cut a long one to a full word (one event lost two
bytes); 1237 let a long count stand and read past the FIFO (ACL packets out of step, bluetoothd restarting). Now a
count that does not fit - not within the FIFO's words, or not SNAP's remainder - is replaced by
4 * (words - 1) + (SNAP mod 4 or 4).

usage: python mk_btrxsync3.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()
a = s.index('		/* (mk_btrxsync.py) the words of the transfer are all in the FIFO now')
b = s.index('		if (bt_rx_trace) {', a)
s = s[:a] + '''		/*
		 * (mk_btrxsync3.py) The transfer's words are all in the FIFO now, the last one flushed with SNAP mod 4 bytes
		 * (0: four). rx_taken can be whole words off (a stale event taken late): a count that does not fit is made
		 * from the FIFO.
		 */
		int32_t fifo = (int32_t)(rd(uart, U_RXFS) & 0x7F);
		if (left <= 0 || left > 4 * fifo || ((uint32_t)left & 3) != (snap & 3)) {
			static uint32_t resyncs;
			int32_t was = left;
			left = fifo > 0 ? 4 * (fifo - 1) + (int32_t)((snap & 3) ? (snap & 3) : 4) : 0;
			if (was != left && resyncs++ < 10) {
				LOG("rx: count out of step: SNAP %u, taken %u, %d words in the FIFO: %d -> %d bytes", snap, rx_taken, fifo,
				    was, left);
			}
		}
''' + s[b:]
open(p, 'w', newline='\n').write(s)
print('ok')
