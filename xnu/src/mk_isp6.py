r"""lavender: the ISP torch commands light the PM660L flash LEDs (patch 1389).

When the flashlight sets TorchLevel, H10ISP sends SetIndividualTorchLEDLevels (0x612: two Q15 u16 LED levels
at +12/+14, 0x6c00 for the Control Centre level 0.85) or SetTorchManualLevel (0x605/0x607), and DisableTorch
(0x602) to turn it off. The driver lights both LEDs with lv_isp_torch_ma (default 60) mA scaled by the
larger level (100 = lv_isp_torch_ma, at most the 100 mA cap of the flash code) until the off command:
lv_torch_cmd() with 0 ms now means "until lv:torch 0".

usage: python mk_isp6.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, subs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (rel, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('bsd/dev/sweet_torch.c', [
    ('''	for (uint32_t t = 0; !bad && t < torch_ms && !torch_stop; t += 250) {
		torch_sleep_ms(torch_ms - t < 250 ? torch_ms - t : 250);
		if (t % 1000 == 0) {''', '''	/* lavender (mk_isp6.py): torch_ms 0 = until lv:torch 0 (the flashlight) */
	for (uint32_t t = 0; !bad && (torch_ms == 0 || t < torch_ms) && !torch_stop; t += 250) {
		torch_sleep_ms(torch_ms == 0 || torch_ms - t >= 250 ? 250 : torch_ms - t);
		if (t % 1000 == 0 && t < 3000) {'''),
])

patch('iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''static IOReturn
isp_command(''', '''extern "C" void lv_torch_cmd(const char *arg);   /* lavender (mk_isp6.py): bsd/dev/sweet_torch.c */
static uint32_t s_isp_torch_ma = 60;

static void
isp_torch(uint32_t level)
{
	char t[24];
	uint32_t ma = level * s_isp_torch_ma / 100;
	if (level == 0) {
		lv_torch_cmd("0");
		return;
	}
	snprintf(t, sizeof(t), "%u 0", ma < 5 ? 5 : ma);
	lv_torch_cmd(t);
}

static IOReturn
isp_command('''),
    ('''	case 0x142:
		what = "config extra (zeros)";
		break;
''', '''	case 0x142:
		what = "config extra (zeros)";
		break;
	case 0x612: {           /* SetIndividualTorchLEDLevels: two u16 levels at +12 */
		uint16_t l0 = 0, l1 = 0;
		if (len >= 16) {
			memcpy(&l0, buf + 12, 2);
			memcpy(&l1, buf + 14, 2);
		}
		isp_torch(((uint32_t)(l0 > l1 ? l0 : l1) * 100) >> 15);   /* Q15 levels */
		what = l0 || l1 ? "torch LED levels: on" : "torch LED levels: off";
		break;
	}
	case 0x605:
	case 0x607:             /* SetTorchManualLevel: level at +12 (0 = keep what 0x612 set) */
		if (a1 != 0) {
			isp_torch(a1);
		}
		what = "torch manual level";
		break;
	case 0x602:
		isp_torch(0);
		what = "torch off";
		break;
'''),
    ('''	PE_parse_boot_argn("lv_isp_sensor", &s_isp_sensor, sizeof(s_isp_sensor));''', '''	PE_parse_boot_argn("lv_isp_sensor", &s_isp_sensor, sizeof(s_isp_sensor));
	PE_parse_boot_argn("lv_isp_torch_ma", &s_isp_torch_ma, sizeof(s_isp_torch_ma));'''),
])
print('mk_isp6: ok')
