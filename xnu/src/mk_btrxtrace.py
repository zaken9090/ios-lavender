"""lavender Bluetooth: bt_debug=2 traces the receive poll - which branch, SNAP, the bytes taken so far, RXFS and the
FIFO words as read.

usage: python mk_btrxtrace.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''static void
bt_rx_poll(void)
{
''', '''static uint32_t bt_rx_trace;                    /* bt_debug=2 */

static void
bt_rx_poll(void)
{
''')
sub('''	PE_parse_boot_argn("bt_debug", &bt_debug, sizeof(bt_debug));
''', '''	PE_parse_boot_argn("bt_debug", &bt_debug, sizeof(bt_debug));
	bt_rx_trace = bt_debug >= 2;
''')
sub('''trace_up++ < 200''', '''(trace_up++ < 200 || bt_debug >= 2)''')
sub('''trace_down++ < 200''', '''(trace_down++ < 200 || bt_debug >= 2)''')
sub('''	uint32_t words = rd(uart, U_RXFS) & 0x7F;
	if ((rd(uart, U_ISR) | rd(uart, 0x10 /* MISR */)) & MISR_RXSTALE) {
		uint32_t snap = rd(uart, U_SNAP);
		int32_t left = (int32_t)(snap - rx_taken);
		while (left > 0) {                      /* by count: a partial word has no RX_READY */
			uint32_t w = rd(uart, U_RF);
''', '''	uint32_t rxfs = rd(uart, U_RXFS);
	uint32_t words = rxfs & 0x7F;
	if ((rd(uart, U_ISR) | rd(uart, 0x10 /* MISR */)) & MISR_RXSTALE) {
		uint32_t snap = rd(uart, U_SNAP);
		int32_t left = (int32_t)(snap - rx_taken);
		if (bt_rx_trace) {
			printf("bt: poll: stale, snap %u taken %u rxfs %#x sr %#x\\n", snap, rx_taken, rxfs, rd(uart, U_SR));
		}
		while (left > 0) {                      /* by count: a partial word has no RX_READY */
			uint32_t w = rd(uart, U_RF);
			if (bt_rx_trace) {
				printf("bt: poll:  word %08x (%d left)\\n", w, left);
			}
''')
sub('''	while (words-- > 0 && (rd(uart, U_SR) & SR_RX_READY)) {
		uint32_t w = rd(uart, U_RF);
''', '''	while (words-- > 0 && (rd(uart, U_SR) & SR_RX_READY)) {
		uint32_t w = rd(uart, U_RF);
		if (bt_rx_trace) {
			printf("bt: poll: full word %08x, rxfs %#x taken %u\\n", w, rxfs, rx_taken);
		}
''')
open(p, 'w', newline='\n').write(s)
print('ok')
