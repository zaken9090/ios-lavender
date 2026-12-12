r"""lavender: cameras, stage 3b - the cameras as the D22 platform has them (patch 1395).

CMCapture names its stream formats ('Photo', 'Video-60', ...) by matching H10ISP's formats against its
per-device setup by values: the sensor size (camera config +0x84 / +0x88 in multi-output mode), binning, FES
output, the exact maximum frame rate. 1394 answered those with zeros, so the Camera app's photo preset never
resolved ("unsupported session preset AVCaptureSessionPresetPhoto"). The D22 platform's channels are fixed:
0 back (wide), 1 back telephoto, 2 front, 3 front infrared; its setup names sensor 0x343 for the back camera
and 0x354 for the front one. Now:
  channels: 3 (lv_isp_ch); 0 = back 0x343 (lv_isp_sensor overrides), 2 = front 0x354, 1 absent
  (module params byte +4 = 0, no channel info)
  back: nine configs (0 4224x3024, 1 4032x3024 (photo), 2 4224x2376 (video 60), 3 2112x1188 2x2 binned 240,
  4/5 4224x2376 sensor -> 2112x2376 FES 120, 6/7 as 0, 8 2112x1512 2x2 binned (low power 4:3))
  front: five configs (0 3856x2340, 1 3122x2336, 2 3840x2160 (video 30), 3 3088x2320 (photo), 4 3856x1170
  vertically binned 60)
  every config: minimum 1 fps, 10-bit raw, sensor size at +0x84 / +0x88, +0x3c 0xffff
  the selected config is kept per channel
Values are what H10ISP's own preset tables expect for these sensors (worked out from its code; no tables
copied here beyond the sizes).

usage: python mk_isp9.py XNU_TREE   (after mk_isp8.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('static uint32_t s_isp_ch = 1;', 'static uint32_t s_isp_ch = 3;   /* (mk_isp9.py: D22 channels 0 back, 1 telephoto (absent), 2 front) */')
sub('static uint32_t s_isp_sensor = 0x353;', 'static uint32_t s_isp_sensor = 0x343;   /* (mk_isp9.py: the back camera of D22) */')
sub('''/* lavender (mk_isp8.py): the sensor configs the 0x353 presets use - w, h, binning h/v */
static const uint16_t isp_cfgs[9][4] = {
	{ 4224, 3024, 0, 0 }, { 4032, 3024, 0, 0 }, { 4224, 2376, 0, 0 }, { 2112, 1188, 1, 1 }, { 2112, 2376, 1, 0 },
	{ 2112, 2376, 1, 0 }, { 4224, 3024, 0, 0 }, { 4224, 3024, 0, 0 }, { 2112, 1512, 1, 1 },
};
#define ISP_NCFG        9
static uint32_t s_isp_cfg_sel = 8;
''', '''/*
 * lavender (mk_isp9.py): the sensor configs the presets of the back (0x343) and front (0x354) sensors use -
 * output w, h; sensor w, h (+0x84 / +0x88); binning h, v; max fps (8.8); FES flag (+0x78)
 */
struct isp_cfg {
	uint16_t w, h, sw, sh, bh, bv, fps, fes;
};
static const struct isp_cfg isp_back[] = {
	{ 4224, 3024, 4224, 3024, 0, 0, 0x1e00, 0 }, { 4032, 3024, 4032, 3024, 0, 0, 0x3c00, 0 },
	{ 4224, 2376, 4224, 2376, 0, 0, 0x3c00, 0 }, { 2112, 1188, 2112, 1188, 1, 1, 0xf000, 0 },
	{ 2112, 2376, 4224, 2376, 0, 0, 0x7800, 1 }, { 2112, 2376, 4224, 2376, 0, 0, 0x7800, 1 },
	{ 4224, 3024, 4224, 3024, 0, 0, 0x1e00, 0 }, { 4224, 3024, 4224, 3024, 0, 0, 0x1e00, 0 },
	{ 2112, 1512, 2112, 1512, 1, 1, 0x3c00, 0 },
};
static const struct isp_cfg isp_front[] = {
	{ 3856, 2340, 3856, 2340, 0, 0, 0x1e00, 0 }, { 3122, 2336, 3122, 2336, 0, 0, 0x1e00, 0 },
	{ 3840, 2160, 3840, 2160, 0, 0, 0x1e00, 0 }, { 3088, 2320, 3088, 2320, 0, 0, 0x1e00, 0 },
	{ 3856, 1170, 3856, 1170, 0, 1, 0x3c00, 0 },
};
#define ISP_NCFG        9
static uint32_t s_isp_cfg_sel[4] = { 8, 0, 3, 0 };

/* a camera on the channel: 0 back, 2 front (1 telephoto and 3 infrared are not there) */
static bool
isp_present(uint32_t ch)
{
	return ch < s_isp_ch && (ch == 0 || ch == 2);
}

static uint32_t
isp_ncfg(uint32_t ch)
{
	return ch == 0 ? sizeof(isp_back) / sizeof(isp_back[0]) : ch == 2 ? sizeof(isp_front) / sizeof(isp_front[0]) : 0;
}
''')
sub('''static void
isp_config(uint8_t *b, uint32_t len, uint32_t at, uint32_t i)
{
	if (i >= ISP_NCFG || at + 0xa0 > len) {
		return;
	}
	bzero(b + at, 0xa0);
	isp_put16(b, len, at + 0x0, isp_cfgs[i][0]);
	isp_put16(b, len, at + 0x2, isp_cfgs[i][1]);
	isp_put16(b, len, at + 0x4, isp_cfgs[i][0]);
	isp_put16(b, len, at + 0x6, isp_cfgs[i][1]);
	isp_put16(b, len, at + 0x8, isp_cfgs[i][2]);
	isp_put16(b, len, at + 0xa, isp_cfgs[i][3]);
	isp_put16(b, len, at + 0xc, 0x1e00);            /* 30 fps max, 8.8 */
	isp_put16(b, len, at + 0xe, 0x0100);            /* 1 fps min */
	isp_put32(b, len, at + 0x44, 1);                /* 10-bit raw */
}''', '''static void
isp_config(uint8_t *b, uint32_t len, uint32_t at, uint32_t ch, uint32_t i)
{
	if (i >= isp_ncfg(ch) || at + 0xa0 > len) {
		return;
	}
	const struct isp_cfg *c = ch == 0 ? &isp_back[i] : &isp_front[i];
	bzero(b + at, 0xa0);
	isp_put16(b, len, at + 0x0, c->w);
	isp_put16(b, len, at + 0x2, c->h);
	isp_put16(b, len, at + 0x4, c->w);
	isp_put16(b, len, at + 0x6, c->h);
	isp_put16(b, len, at + 0x8, c->bh);
	isp_put16(b, len, at + 0xa, c->bv);
	isp_put16(b, len, at + 0xc, c->fps);            /* max fps, 8.8 */
	isp_put16(b, len, at + 0xe, 0x0100);            /* 1 fps min */
	isp_put32(b, len, at + 0x3c, 0xffff);
	isp_put32(b, len, at + 0x44, 1);                /* 10-bit raw */
	b[at + 0x78] = (uint8_t)c->fes;
	isp_put32(b, len, at + 0x84, c->sw);            /* the sensor's size: what CMCapture matches formats by */
	isp_put32(b, len, at + 0x88, c->sh);
}''')
sub('''		if (a0 < s_isp_ch) {
			isp_put32(buf, len, 0x20, s_isp_sensor);
			isp_put32(buf, len, 0x3c, a0 == 0 ? 1 : 0);
			isp_put32(buf, len, 0x60, ISP_NCFG);
		}
		what = "channel info: torch on channel 0, 9 configs";
		break;
	case 0x106:
		isp_config(buf, len, 0x10, a1);
		what = a1 < ISP_NCFG ? "camera config" : "camera config: no such index";
		break;
	case 0x105:
		isp_put32(buf, len, 0xc, s_isp_cfg_sel);
		isp_config(buf, len, 0x10, s_isp_cfg_sel);
		what = "current camera config";
		break;
	case 0x107:
		if (a1 < ISP_NCFG) {
			s_isp_cfg_sel = a1;
		}
		what = "camera config select";
		break;''', '''		if (isp_present(a0)) {
			isp_put32(buf, len, 0x20, a0 == 0 ? s_isp_sensor : 0x354);
			isp_put32(buf, len, 0x3c, a0 == 0 ? 1 : 0);
			isp_put32(buf, len, 0x60, isp_ncfg(a0));
		}
		what = a0 == 0 ? "channel info: back 0x343, torch" : a0 == 2 ? "channel info: front 0x354" : "channel info: none";
		break;
	case 0x106:
		isp_config(buf, len, 0x10, a0, a1);
		what = a1 < isp_ncfg(a0) ? "camera config" : "camera config: no such index";
		break;
	case 0x105:
		if (a0 < 4) {
			isp_put32(buf, len, 0xc, s_isp_cfg_sel[a0]);
			isp_config(buf, len, 0x10, a0, s_isp_cfg_sel[a0]);
		}
		what = "current camera config";
		break;
	case 0x107:
		if (a0 < 4 && a1 < isp_ncfg(a0)) {
			s_isp_cfg_sel[a0] = a1;
		}
		what = "camera config select";
		break;''')
sub('''	if (selector == 14 && args->scalarInputCount >= 1 && args->scalarInput[0] < s_isp_ch &&''',
    '''	if (selector == 14 && args->scalarInputCount >= 1 && isp_present((uint32_t)args->scalarInput[0]) &&''')
open(path, 'w', newline='').write(s)
print('mk_isp9: ok')
