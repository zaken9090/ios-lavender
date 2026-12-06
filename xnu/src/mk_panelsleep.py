"""lavender: the panel really sleeps when iOS turns the display off (patch 1267).

Display off only switched the WLED off: the panel, the DSI link and the MDP went on scanning the last frame 60
times a second (about 600 MB/s of DRAM reads with nothing to see). With boot-arg lv_panel_sleep:
  bit 0 (1): the DSI0 controller (SDM660 mdss_dsi_ctrl0, 0xc994000, the same DSI 6G register map the topaz
             code already drives) is mapped, so setPanelOn() sends the DCS commands it has: off = 0x28 display
             off, 0x10 sleep in; on = 0x11 sleep out, 120 ms, 0x29 display on. While off, the vsync tick shows
             one black frame of its own instead of fading the last one.
  bit 1 (2): after sleep in, INTF_1's timing engine stops (no more scanout, MDP fetch or DSI video); before
             sleep out it starts again and runs a frame first.
Default 0 = as before. The touch controller is in the same chip (NT36672A TDDI): its once-a-second safety read
shows whether it still answers after sleep out ("SWEET TOUCH: read failed" otherwise).

usage: python mk_panelsleep.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	fDsi = NULL;    /* lavender: no SM6225 DSI controller */
''', '''	fDsi = NULL;    /* lavender: no SM6225 DSI controller */
	/* lavender (mk_panelsleep.py): lv_panel_sleep bit 0 - the SDM660 DSI0 controller for the panel's DCS sleep */
	fPanelSleep = 0;
	(void)PE_parse_boot_argn("lv_panel_sleep", &fPanelSleep, sizeof(fPanelSleep));
	if ((fPanelSleep & 1) != 0) {
		fDsi = (volatile uint8_t *)ml_io_map(0x0c994000, 0x1000);
	}
''')
sub('''	volatile uint8_t *fDsi;
''', '''	volatile uint8_t *fDsi;
	uint32_t      fPanelSleep;    /* lavender: boot-arg lv_panel_sleep (mk_panelsleep.py) */
	bool          fScanStopped;   /* INTF_1's timing engine stopped while the panel sleeps */
''')
sub('''	uint8_t first[4] = { (uint8_t)(on ? 0x11 : 0x28), 0, 0x05, 0x80 };''', '''	if (on && fScanStopped && fIntf1 != NULL) {
		fIntf1[0x800 / 4] = 1;          /* lavender (mk_panelsleep.py): scanout again, a frame before sleep out */
		__asm__ volatile ("dsb sy" ::: "memory");
		fScanStopped = false;
		IOSleep(34);
	}
	uint8_t first[4] = { (uint8_t)(on ? 0x11 : 0x28), 0, 0x05, 0x80 };''')
sub('''	if (!on) {
		IOSleep(120);
	}
	IOLog("SWEET FB: panel %s: %s\\n", on ? "sleep out, display on" : "display off, sleep in",
	    done ? "done" : "NO DONE");''', '''	if (!on) {
		IOSleep(120);
	}
	if (!on && done && (fPanelSleep & 2) != 0 && fIntf1 != NULL) {
		fIntf1[0x800 / 4] = 0;          /* lavender (mk_panelsleep.py): INTF_1 timing engine off */
		__asm__ volatile ("dsb sy" ::: "memory");
		fScanStopped = true;
	}
	IOLog("SWEET FB: panel %s: %s%s\\n", on ? "sleep out, display on" : "display off, sleep in",
	    done ? "done" : "NO DONE", fScanStopped ? ", scanout stopped" : "");''')
open(path, 'w', newline='\n').write(s)
print('ok')
