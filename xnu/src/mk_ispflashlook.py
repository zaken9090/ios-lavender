r"""lavender: the display flash lights in the scene's colour, and its still waits for the light (patch 1441).

The front camera's display flash showed a flat dark purple, not a bright light. H10ISP colours its layer with the
AWB section's RGB estimate (section 4, +0xac/+0xae/+0xb0; each value / 65536 is one channel of the colour, alpha 1).
We wrote the white-balance gains there (1.0 = 0x1000), so the colour was about 0.06-0.12 in each channel. The
estimate is the light's colour: the inverse of the gains, the strongest channel at 0xffff - a flash in the colour
of the room's light, as the iPhone's True Tone flash.

H10ISP sets the layer 15 ms before the capture command; the panel shows it a frame or two later. A still taken with
the display flash now waits lv_isp_flash_wait ms (default 150) after the capture command, so the picture has the
light in it.

usage: python mk_ispflashlook.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:80])
    s = s.replace(old, new)


rep('''		case 4:         /* AWB: stable, colour temperature, the computed / grey world / current gains */
			isp_put16(b, len, 0x004, 1);
			isp_put32(b, len, 0x008, 5000);
			for (uint32_t i = 0; i < 3; i++) {
				isp_put16(b, len, 0x00c + 2 * i, wb[i]);
				isp_put16(b, len, 0x08c + 2 * i, wb[i]);
				isp_put16(b, len, 0x0ac + 2 * i, wb[i]);
			}
			break;''', '''		case 4: {       /* AWB: stable, colour temperature, the computed / grey world gains, the light's estimate */
			isp_put16(b, len, 0x004, 1);
			isp_put32(b, len, 0x008, 5000);
			/* lavender (mk_ispflashlook.py): +0xac the light's RGB estimate (the inverse of the gains, the strongest
			 * channel 0xffff; the display flash takes its colour from it) */
			uint32_t gmin = wb[0];
			for (uint32_t i = 1; i < 3; i++) {
				gmin = wb[i] < gmin ? wb[i] : gmin;
			}
			for (uint32_t i = 0; i < 3; i++) {
				isp_put16(b, len, 0x00c + 2 * i, wb[i]);
				isp_put16(b, len, 0x08c + 2 * i, wb[i]);
				isp_put16(b, len, 0x0ac + 2 * i, (uint16_t)(wb[i] ? 65535u * gmin / wb[i] : 0xffff));
			}
			break;
		}''')

rep('''static uint32_t s_isp_flash = 1;
''', '''static uint32_t s_isp_flash = 1;
/* lavender (mk_ispflashlook.py): a still with the display flash waits this long (ms) after the capture command */
static uint32_t s_isp_flash_wait = 150;
static uint64_t s_isp_flash_t0;
''')

rep('''			s_isp_flash_still = s_isp_flash;
''', '''			s_isp_flash_still = s_isp_flash;
			s_isp_flash_t0 = mach_absolute_time();  /* (mk_ispflashlook.py) */
''')

rep('''	if (still && isp_take_pair(2, 3, &bi, &bm)) {''', '''	/* lavender (mk_ispflashlook.py): the display flash's light is on the panel a frame or two after the command */
	if (still && s_isp_flash_still && s_isp_flash_wait != 0) {
		uint64_t fns = 0;
		absolutetime_to_nanoseconds(mach_absolute_time() - s_isp_flash_t0, &fns);
		still = fns / 1000000 >= s_isp_flash_wait;
	}
	if (still && isp_take_pair(2, 3, &bi, &bm)) {''')

rep('''		(void)PE_parse_boot_argn("lv_isp_flash", &s_isp_flash, sizeof(s_isp_flash));
''', '''		(void)PE_parse_boot_argn("lv_isp_flash", &s_isp_flash, sizeof(s_isp_flash));
		(void)PE_parse_boot_argn("lv_isp_flash_wait", &s_isp_flash_wait, sizeof(s_isp_flash_wait));
''')
open(path, 'w', newline='').write(s)
