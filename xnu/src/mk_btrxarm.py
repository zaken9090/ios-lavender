"""lavender Bluetooth: the receive transfer is armed again only at its stale event, not after every batch of words.

Run bu1 (bt_debug=2): "SNAP 33, taken 76, 3 words in the FIFO" - SNAP held the last 33 bytes only, the 44 before
them (five packets, read as full words over several polls, DMRX written again after each) were counted by nobody:
writing DMRX with the line idle began a new count, with no stale event for the old one. The words behind the
transfer's flushed last word were then the next packets, and 1238's count from the FIFO took them apart
("stray byte 00 13 05 01" under A2DP streaming, run btz). With the transfer armed once, SNAP counts every byte since
the last stale event and "SNAP - taken" is right. bt_rearm=1: the write after every batch, as before.

usage: python mk_btrxarm.py XNU_TREE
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
static uint32_t bt_rearm;                       /* bt_rearm=1: DMRX written again after every batch of words */
''')
sub('''	bt_rx_trace = bt_debug >= 2;
''', '''	bt_rx_trace = bt_debug >= 2;
	PE_parse_boot_argn("bt_rearm", &bt_rearm, sizeof(bt_rearm));
''')
sub('''	if (got) {
		/* msm_handle_rx_dm: re-arm after every batch, not only at stale */
''', '''	if (got && bt_rearm) {
		/* msm_handle_rx_dm: re-arm after every batch, not only at stale; (mk_btrxarm.py) loses the count */
''')
open(p, 'w', newline='\n').write(s)
print('ok')
