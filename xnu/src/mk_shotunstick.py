"""lavender: a screenshot cut off half-way no longer slows every frame (patch 1190).

While lv:shot sends the panel's frame over USB, the presenter holds new frames (sweet_shot_busy,
mk_shotfreeze.py) and waits up to 3 s a frame for the last piece to go. In run tr1 the USB link stopped
in the middle of a screenshot after the unlock: the flag stayed set, every frame waited the full 3 s,
and the screen showed stale frames - panels in the wrong places or gone, "blinking and twitching"
(the user) - while iOS itself kept running.

Now the presenter gives up after one such wait (clears the flag, logs it once), and a bus reset or
disconnect drops a screenshot in flight together with the flag.

usage: python mk_shotunstick.py XNU_TREE   (after mk_gpupoolsize.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


fb = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
patch(fb, '''		for (int t = 0; sweet_shot_busy && t < 1500; t++) {
			IOSleep(2);
		}
''', '''		for (int t = 0; sweet_shot_busy && t < 1500; t++) {
			IOSleep(2);
		}
		if (sweet_shot_busy) {
			/* lavender (mk_shotunstick.py): the screenshot never finished (USB gone): stop holding frames */
			sweet_shot_busy = 0;
			static uint32_t told;
			if (told++ < 4) {
				IOLog("SWEET FB: screenshot did not finish in 3 s, frames no longer held\\n");
			}
		}
''')
usb = f'{tree}/bsd/dev/sweet_usb.c'
patch(usb, '''	dwc_wr(DALEPENA, 0x3);
	ud.configured = false;
	ud.tx_busy = false;
}''', '''	dwc_wr(DALEPENA, 0x3);
	ud.configured = false;
	ud.tx_busy = false;
	ud.shot_pending = false;                    /* lavender (mk_shotunstick.py): a screenshot in flight is gone */
	ud.shot_left = 0;
	sweet_shot_busy = 0;
}''')
print('ok')
