r"""lavender: a still taken with the display flash says the flash fired (patch 1440).

After a front-camera photo the screen stayed one flat dark colour and the UI took no touches (run cf1214zt). The
front camera flashes with the display: StillImageCaptureNow sends PrepareCommand (op 0x135, argument 1), puts a
full-screen layer of its own over the display (H10ISPDisplayStrobeSetScreenBrightness / SetScreenColor), waits
15 ms and sends the capture command (op 0x21c). Without the display flash, the capture command comes alone.
MyH10ISPFrameReceivedProc takes the layer down when the still's metadata says the flash fired: section 0, byte +0x2a
(it then posts PreFlashComplete and FlashFired). Our still left that byte 0, so the layer stayed for good.

Now a capture command that follows a prepare command with argument 1 marks its still: section 0 +0x2a = 1.
lv_isp_flash=0 leaves the byte 0 as before.

usage: python mk_ispflash.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:80])
    s = s.replace(old, new)


rep('''static volatile uint32_t s_isp_still_req;
''', '''static volatile uint32_t s_isp_still_req;
/* lavender (mk_ispflash.py): the display flash was prepared (op 0x135, 1) / the next still had it; lv_isp_flash */
static volatile uint32_t s_isp_flash_prep, s_isp_flash_still;
static uint32_t s_isp_flash = 1;
''')

# the still's metadata: section 0 +0x2a = the flash fired
rep('''		m[sec2 + 0xf] = 0;                      /* pre-bracketing */
''', '''		m[sec2 + 0xf] = 0;                      /* pre-bracketing */
		/* lavender (mk_ispflash.py): taken with the display flash: the flash fired (H10ISP takes its layer
		 * off the display for this) */
		if (s_isp_flash_still && offs[0] != 0) {
			m[offs[0] + 0x2a] = 1;
		}
''')
rep('''	OSSafeReleaseNULL(si);
	OSSafeReleaseNULL(sm);
	OSAsyncReference64 ref;''', '''	OSSafeReleaseNULL(si);
	OSSafeReleaseNULL(sm);
	if (s_isp_flash_still) {
		LOG("t=%u still %u: taken with the display flash", isp_ms(), fno);
		s_isp_flash_still = 0;
	}
	OSAsyncReference64 ref;''')

rep('''		s_isp_still_req++;
		what = "still capture: one still";
		break;
''', '''		s_isp_still_req++;
		what = "still capture: one still";
		/* lavender (mk_ispflash.py): after the display flash's prepare command */
		if (s_isp_flash_prep) {
			s_isp_flash_prep = 0;
			s_isp_flash_still = s_isp_flash;
			what = "still capture: one still, display flash";
		}
		break;
	case 0x135:
		/* lavender (mk_ispflash.py): PrepareCommand; argument 1 comes before a still with the display flash */
		s_isp_flash_prep = a1 == 1;
		what = a1 == 1 ? "prepare: a still with the display flash" : "prepare";
		break;
''')

rep('''		s_isp_still_req = 0;                    /* (mk_ispstillreq.py) */
''', '''		s_isp_still_req = 0;                    /* (mk_ispstillreq.py) */
		s_isp_flash_prep = 0;                   /* (mk_ispflash.py) */
		s_isp_flash_still = 0;
		(void)PE_parse_boot_argn("lv_isp_flash", &s_isp_flash, sizeof(s_isp_flash));
''')
open(path, 'w', newline='').write(s)
