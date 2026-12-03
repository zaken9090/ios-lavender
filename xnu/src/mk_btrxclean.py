"""lavender Bluetooth: bt_rearm (1239 / 1240) removed - both tries failed (runs bu2, bu3: without DMRX written
after a batch of words the stale event for a packet's last bytes never came). The write after every batch is
unconditional again, as before 1239.

usage: python mk_btrxclean.py XNU_TREE
"""
import sys

p = f'{sys.argv[1]}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:60], s.count(old))
    s = s.replace(old, new)


sub('''static uint32_t bt_rearm = 3;                   /* after a batch of words: 1 DMRX written again, 2 stale enabled */
''', '')
sub('''	PE_parse_boot_argn("bt_rearm", &bt_rearm, sizeof(bt_rearm));
''', '')
sub('''		if (bt_rearm & 1) {
			wr(uart, U_DMRX, 0xFFFFFF);
		}
		if (bt_rearm & 2) {
			wr(uart, U_CR, CR_STALE_EN);
		}
''', '''		wr(uart, U_DMRX, 0xFFFFFF);
		wr(uart, U_CR, CR_STALE_EN);
''')
open(p, 'w', newline='\n').write(s)
print('ok')
