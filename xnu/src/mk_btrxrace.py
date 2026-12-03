"""lavender Bluetooth: the receive poll's race with the stale event.

bt_rx_poll looked at the stale bit, then took RXFS's word count as "full words". A stale event between the two reads
flushes the last, partial word into the FIFO, where RXFS counts it like a full one: its padding went up as data (the
"stray byte 0x00" lines, hundreds a minute) and rx_taken ran ahead of the hardware's count, so now and then a byte
of the next packet was dropped - a Command Complete without its Num_HCI_Command_Packets byte ("04 0e 04 0b 20 00 00"),
which bluetoothd takes for an event of a command it never sent ("orphan event", "Bluetooth error - restarting",
reason 635): Bluetooth switched itself off while pairing or when the scan changed. Now the stale bit is read again
after the word count; if it is set, the words are taken by the hardware's byte count.

usage: python mk_btrxrace.py XNU_TREE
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
	if ((rd(uart, U_ISR) | rd(uart, 0x10 /* MISR */)) & MISR_RXSTALE) {
''', '''static void
bt_rx_poll(void)
{
	/*
	 * The word count first, the stale bit after it: with no stale event up to the second read, the words counted
	 * are full ones (a stale event flushes the partial word into the FIFO, where RXFS counts it too).
	 */
	uint32_t words = rd(uart, U_RXFS) & 0x7F;
	if ((rd(uart, U_ISR) | rd(uart, 0x10 /* MISR */)) & MISR_RXSTALE) {
''')
sub('''	uint32_t words = rd(uart, U_RXFS) & 0x7F;      /* full words now; a partial one stays for the stale branch */
	while (words-- > 0''', '''	while (words-- > 0''')
open(p, 'w', newline='\n').write(s)
print('ok')
