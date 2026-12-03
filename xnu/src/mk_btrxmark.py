"""lavender Bluetooth: SNAP counts from the last idle moment of the line - the receive poll remembers where that was.

Run bu1 (bt_debug=2): "SNAP 33, taken 76, 3 words in the FIFO". Five packets (44 bytes, whole words) had been read
as full words, the line then stood idle past the stale timeout with nothing left to flush: no stale event, and the
count began again. The next transfer's SNAP (33) counted from there; its flushed last word (1 byte) was the first of
the three words, two packets behind it, and 1238's count from the FIFO took them apart ("stray byte 00 13 05 01"
under A2DP streaming, run btz). Runs bu2 / bu3 (1239, 1240: bt_rearm 0 and 2): without DMRX written after a batch
the stale event for a packet's last bytes never came - the write stays.

rx_mark: rx_taken at the last poll that found the FIFO empty. At a stale event the count left is SNAP - taken; if
that does not fit, SNAP - (taken - mark); only then 1238's count from the FIFO. "Fits": not negative, within the
FIFO's words, SNAP's remainder modulo 4.

usage: python mk_btrxmark.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''static uint32_t bt_rx_trace;                    /* bt_debug=2 */
''', '''static uint32_t bt_rx_trace;                    /* bt_debug=2 */
static uint32_t rx_mark;                        /* rx_taken when the FIFO was last found empty (mk_btrxmark.py) */
''')
a = s.index('		/*\n		 * (mk_btrxsync3.py)')
b = s.index('		if (bt_rx_trace) {', a)
s = s[:a] + '''		/*
		 * (mk_btrxsync3.py, mk_btrxmark.py) The transfer's last word is flushed with SNAP mod 4 bytes (0: four);
		 * words of later packets can stand behind it. SNAP counts from the last stale event or, with nothing left
		 * to flush when the line went idle, from that idle moment (rx_mark): no event came for it.
		 */
		int32_t fifo = (int32_t)(rd(uart, U_RXFS) & 0x7F);
#define BT_FITS(l) ((l) >= 0 && (l) <= 4 * fifo && ((uint32_t)(l) & 3) == (snap & 3))
		if (!BT_FITS(left)) {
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
#undef BT_FITS
''' + s[b:]
sub('''		rx_taken = 0;
		wr(uart, U_CR, CR_RESET_STALE);
		wr(uart, U_DMRX, 0xFFFFFF);
		wr(uart, U_CR, CR_STALE_EN);
		return;
	}
''', '''		rx_taken = rx_mark = 0;
		wr(uart, U_CR, CR_RESET_STALE);
		wr(uart, U_DMRX, 0xFFFFFF);
		wr(uart, U_CR, CR_STALE_EN);
		return;
	}
	if (words == 0) {
		rx_mark = rx_taken;
	}
''')
open(p, 'w', newline='\n').write(s)
print('ok')
