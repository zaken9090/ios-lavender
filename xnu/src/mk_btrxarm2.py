"""lavender Bluetooth: bt_rearm is a mask - 1: DMRX written after every batch of words, 2: the stale event enabled
again after it. Default 3, as before 1239.

Run bu2 (1239, neither): "packet stuck: 04 0e 04 01 00 have 4 need 7" and a firmware segment with no answer - with
nothing after a batch the stale event for the transfer's last bytes did not come.

usage: python mk_btrxarm2.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''static uint32_t bt_rearm;                       /* bt_rearm=1: DMRX written again after every batch of words */
''', '''static uint32_t bt_rearm = 3;                   /* after a batch of words: 1 DMRX written again, 2 stale enabled */
''')
sub('''	if (got && bt_rearm) {
		/* msm_handle_rx_dm: re-arm after every batch, not only at stale; (mk_btrxarm.py) loses the count */
		wr(uart, U_DMRX, 0xFFFFFF);
		wr(uart, U_CR, CR_STALE_EN);
	}
''', '''	if (got) {
		/* msm_handle_rx_dm: re-arm after every batch, not only at stale */
		if (bt_rearm & 1) {
			wr(uart, U_DMRX, 0xFFFFFF);
		}
		if (bt_rearm & 2) {
			wr(uart, U_CR, CR_STALE_EN);
		}
	}
''')
open(p, 'w', newline='\n').write(s)
print('ok')
