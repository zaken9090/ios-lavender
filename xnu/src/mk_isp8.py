r"""lavender: cameras, stage 3a - camera configs for H10ISP's capture stream (patch 1394).

The Camera app opened with a black preview: H10ISP.mediacapture creates the capture stream only when its
static per-sensor table of output presets has entries for the sensor ID the channel reports, and every
preset's sensor config index must answer CAMERA_CONFIG_GET. The reported ID is now 0x353 (a pre-A12 sensor
whose table needs no LiDAR; lv_isp_sensor= still overrides) with nine sensor configs, the dimensions the
presets use:
  0 4224x3024, 1 4032x3024, 2 4224x2376, 3 2112x1188 (2x2 binned), 4/5 2112x2376 (horizontally binned),
  6/7 as 0, 8 2112x1512 (2x2 binned, 4:3 - the preview's)
each 1..30 fps (8.8 fixed point), 10-bit raw. Further replies:
  0x10d channel info: +0x60 = 9 configs
  0x106 CAMERA_CONFIG_GET (+0xc index): the 0xa0-byte config at +0x10
  0x105 CAMERA_CURRENT_CONFIG_GET: the selected index at +0xc, its config at +0x10
  0x107 CAMERA_CONFIG_SELECT (+0xc index): remembered
  0x814 GetRelativeZoomFactor: 0x400 (1.0) at +0xc
  0xd02 FACE_DETECTION_CONFIG_GET: 10 faces at +0x10
Everything else still answers zeros and is logged.

usage: python mk_isp8.py XNU_TREE   (after mk_camraw3.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static uint32_t s_isp_sensor = 0x149;''', '''static uint32_t s_isp_sensor = 0x353;   /* (mk_isp8.py: a preset table without LiDAR) */''')
sub('''static IOReturn
isp_command(const char *who, uint64_t uaddr, uint64_t ulen)
{''', '''/* lavender (mk_isp8.py): the sensor configs the 0x353 presets use - w, h, binning h/v */
static const uint16_t isp_cfgs[9][4] = {
	{ 4224, 3024, 0, 0 }, { 4032, 3024, 0, 0 }, { 4224, 2376, 0, 0 }, { 2112, 1188, 1, 1 }, { 2112, 2376, 1, 0 },
	{ 2112, 2376, 1, 0 }, { 4224, 3024, 0, 0 }, { 4224, 3024, 0, 0 }, { 2112, 1512, 1, 1 },
};
#define ISP_NCFG        9
static uint32_t s_isp_cfg_sel = 8;

static void
isp_put16(uint8_t *b, uint32_t len, uint32_t off, uint16_t v)
{
	if (off + 2 <= len) {
		memcpy(b + off, &v, 2);
	}
}

/* the 0xa0-byte sCIspCameraConfig of index i at b + at */
static void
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
}

static IOReturn
isp_command(const char *who, uint64_t uaddr, uint64_t ulen)
{''')
sub('''			isp_put32(buf, len, 0x60, 1);
		}
		what = "channel info: torch on channel 0, 1 config";
		break;
	case 0x106:
		what = "camera config (zeros)";
		break;''', '''			isp_put32(buf, len, 0x60, ISP_NCFG);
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
		break;
	case 0x814:
		isp_put16(buf, len, 0xc, 0x400);
		what = "relative zoom factor 1.0";
		break;
	case 0xd02:
		isp_put32(buf, len, 0x10, 10);
		what = "face detection: 10 faces";
		break;''')
open(path, 'w', newline='').write(s)
print('mk_isp8: ok')
