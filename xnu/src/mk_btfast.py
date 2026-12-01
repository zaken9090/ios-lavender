"""lavender: Bluetooth UART at 3.2 Mbit/s (patch 1222; boot-arg lv_bt_speed=115200: as before).

The host UART and the WCN3990 ran at 115200 (NVM tag 17 edited to it): ~11 KB/s, below what A2DP needs
(SBC ~40 KB/s); run bp1: the user's headset paired and played its tone, then the link dropped. As Linux
hci_qca qca_setup / qca_set_speed for wcn3990, before the rampatch: RTS deasserted (no flow), EDL
0xFC48 {0x11} (3.2 Mbit/s, the speed the stock NVM and DT max-speed have), the request out, ~2 ms, the
host to 3.2 Mbit/s (blsp2_uart1_apps_clk 51.2 MHz = GPLL0 * 32 / 375, CSR 0xff: clock / 16), flow
control on again, then the controller's vendor event at the new speed (dropped). NVM tag 17 then says
3.2 Mbit/s too, and the receive stale timeout is 1023 characters (3.2 ms, as 31 were at 115200). No event in 100 ms: the host goes back to 115200 and the old setup goes on.

usage: python mk_btfast.py XNU_TREE   (after mk_hangdumpsmmu.py)
"""
import sys

tree = sys.argv[1]
p = f'{tree}/iokit/Kernel/arm/LavenderBT.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''/* rate = 7372800: base 460800 / divisor; codes from msm_serial's table */''', '''/* lavender (mk_btfast.py): the UART core clock from GPLL0 * m / n (7.3728 MHz: 192 / 15625; 51.2 MHz: 32 / 375) */
static void
bt_clock_rate(uint32_t m, uint32_t n)
{
	const uint32_t mask = 0xffff;
	wr(gcc, 0x2700c + 0x8, m);
	wr(gcc, 0x2700c + 0xc, ~(n - m) & mask);
	wr(gcc, 0x2700c + 0x10, ~n & mask);
	wr(gcc, 0x2700c + 0x4, (1u << 0) | (1u << 8) | (2u << 12));
	wr(gcc, 0x2700c, rd(gcc, 0x2700c) | 1);
	for (int i = 0; i < 1000 && (rd(gcc, 0x2700c) & 1); i++) {
		IODelay(10);
	}
}

static uint32_t bt_speed = 3200000;     /* lv_bt_speed (mk_btfast.py): 3200000 or 115200 */
static bool bt_fast;                    /* the chip and the host run at 3.2 Mbit/s */

/* rate = 7372800: base 460800 / divisor; codes from msm_serial's table */''')

sub('''		if (id == 17 && tl >= 3) {
			t[12] &= (uint8_t)~0x80u;      /* no software in-band sleep */
			t[14] = 0;                      /* 115200 */''', '''		if (id == 17 && tl >= 3) {
			t[12] &= (uint8_t)~0x80u;      /* no software in-band sleep */
			t[14] = bt_fast ? 0x11 : 0;     /* 3.2 Mbit/s (mk_btfast.py) or 115200 */''')

sub('''	LOG("version: product %#x patch %#x rom %#x soc %#x -> crbtfw%02x / crnv%02x", product, patch, rom, soc, romv, romv);''',
    '''	LOG("version: product %#x patch %#x rom %#x soc %#x -> crbtfw%02x / crnv%02x", product, patch, rom, soc, romv, romv);
	PE_parse_boot_argn("lv_bt_speed", &bt_speed, sizeof(bt_speed));
	if (bt_speed == 3200000) {
		/* mk_btfast.py: Linux qca_set_speed for wcn3990 */
		uint8_t code = 0x11, ev = 0, eb[255], el = 0;
		wr(uart, U_MR1, 0);                     /* no automatic RFR ... */
		wr(uart, U_CR, CR_RESET_RFR);           /* ... and RTS deasserted: the chip holds back */
		bt_send(0xFC48, &code, 1);
		for (int k = 0; k < 100000 && !(rd(uart, U_SR) & SR_TX_EMPTY); k++) {
			IODelay(1);
		}
		IODelay(2000);
		bt_clock_rate(32, 375);                 /* 51.2 MHz */
		bt_uart_baud(0xff);                     /* clock / 16 = 3.2 Mbit/s */
		/*
		 * The stale timeout counts characters: 31 was 2.7 ms at 115200, longer than the 1 ms poll; at
		 * 3.2 Mbit/s it is 0.1 ms and several transfers ended between two polls - SNAP keeps only the
		 * last one's count, bytes went missing (Read_Local_Version shifted by one, BlueTool restarted,
		 * run bf1). 1023 characters (LSB 31, MSB 31 << 7): 3.2 ms, as before.
		 */
		wr(uart, U_IPR, 31u | (31u << 7) | 0x20);
		rx_head = rx_tail = rx_taken = 0;
		wr(uart, U_MR1, 48u | (1u << 7) | (1u << 6));
		wr(uart, U_CR, 13u << 4);               /* SET_RFR */
		bool got = false;
		for (int n = 0; n < 4 && bt_event(&ev, eb, &el, 100); n++) {
			LOG("speed: event %#04x len %u: %02x %02x %02x %02x", ev, el, eb[0], eb[1], eb[2], eb[3]);
			got = true;
			if (ev == 0xff || ev == 0x0e) {
				break;
			}
		}
		if (got) {
			bt_fast = true;
			LOG("speed: 3.2 Mbit/s (chip and host)");
		} else {
			wr(uart, U_MR1, 0);
			wr(uart, U_CR, CR_RESET_RFR);
			bt_clock_rate(192, 15625);
			bt_uart_baud(0xcc);
			rx_head = rx_tail = rx_taken = 0;
			wr(uart, U_MR1, 48u | (1u << 7) | (1u << 6));
			wr(uart, U_CR, 13u << 4);
			LOG("speed: no event at 3.2 Mbit/s - back to 115200");
		}
	}''')
open(p, 'w', newline='\n').write(s)
print('ok')
