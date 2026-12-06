"""lavender: the Bluetooth receive thread backs off when the line is quiet (patch 1282, PLAN-DRIVERS idle goal).

bt_serve's receive loop read the UART every 1 ms for ever (1000 wake-ups a second with Bluetooth on). The UART runs
with hardware flow control (auto RFR at 48, CTS gating TX, mk_bt3.py): with the FIFO not drained the chip is held
back, nothing is lost. Now, after 200 quiet passes with no packet half read, the loop waits up to lv_bt_idle_ms
(default 10; 1 = the old 1 ms polling); any transmit (bt_put) wakes it and brings back 1 ms polling, so a command's
answer is read at once. Traffic (A2DP's completed-packet events) keeps it at 1 ms.

usage: python mk_btidle.py XNU_TREE
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static void
bt_put(const uint8_t *p, uint32_t n)
{''', '''/* mk_btidle.py: the quiet receive loop waits on bt_rx_wake; a transmit wakes it */
static int bt_rx_wake;
static volatile bool bt_tx_kick;
static uint32_t bt_idle_ms = 10;

static void
bt_put(const uint8_t *p, uint32_t n)
{''')
sub('''		wr(uart, U_TF, p[i]);
	}
	for (int k = 0; k < 100000 && !(rd(uart, U_SR) & SR_TX_EMPTY); k++) {
		IODelay(1);
	}
}''', '''		wr(uart, U_TF, p[i]);
	}
	for (int k = 0; k < 100000 && !(rd(uart, U_SR) & SR_TX_EMPTY); k++) {
		IODelay(1);
	}
	bt_tx_kick = true;                              /* mk_btidle.py: the answer comes soon */
	thread_wakeup((event_t)&bt_rx_wake);
}''')
sub('''	PE_parse_boot_argn("bt_debug", &bt_debug, sizeof(bt_debug));
	bt_rx_trace = bt_debug >= 2;''', '''	PE_parse_boot_argn("bt_debug", &bt_debug, sizeof(bt_debug));
	bt_rx_trace = bt_debug >= 2;
	(void)PE_parse_boot_argn("lv_bt_idle_ms", &bt_idle_ms, sizeof(bt_idle_ms));
	bt_idle_ms = bt_idle_ms < 1 ? 1 : bt_idle_ms > 100 ? 100 : bt_idle_ms;
	LOG("rx: quiet line polled every %u ms (lv_bt_idle_ms)", bt_idle_ms);''')
sub('''		if (rx_head == rx_tail) {
			IOSleep(1);
			idle_ms++;''', '''		if (rx_head == rx_tail) {
			if (bt_tx_kick) {
				bt_tx_kick = false;
				idle_ms = 0;
			}
			if (bt_idle_ms > 1 && have == 0 && idle_ms >= 200) {
				/* mk_btidle.py: quiet for 200 passes - flow control holds the chip, wait longer */
				assert_wait_timeout((event_t)&bt_rx_wake, THREAD_UNINT, bt_idle_ms, 1000 * NSEC_PER_USEC);
				thread_block(THREAD_CONTINUE_NULL);
			} else {
				IOSleep(1);
			}
			idle_ms = idle_ms < 100000 ? idle_ms + 1 : idle_ms;''')
open(p, 'w', newline='\n').write(s)
print('ok')
