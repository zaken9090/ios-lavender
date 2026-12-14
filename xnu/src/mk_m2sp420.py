r"""lavender: the scaler writes 'p420' (packed 10-bit 4:2:0) - the time-lapse preview on the scaler (patch 1445).

D22's display pipe takes video as packed 10-bit (AVCaptureSession.plist: displayPipeRequiresPacked10BitPixelFormat
ForP3Input), so the Camera's preview scaler writes 1080x1920 'p420'. In time-lapse the ISP frames are 1920x1080, so
the preview is a pure rotation: VTPixelRotationSession tries the hardware scaler ("Celeste": AppleM2ScalerCSCDriver,
used when its IOSurfaceAcceleratorCapabilitiesDict has IOSurfaceAcceleratorFormatOut2PlanesPacked42010), then Metal,
then software - and the software rotation refuses colour dictionaries that differ (the frame names its primaries,
the p420 pool does not): -12219 on every frame, the time-lapse preview stayed blurred and nothing was recorded.
(Video mode scales 2304x1296 -> 1080x1920 through VideoToolbox's software transfer chain, which converts; this
patch does not change that path.)

Now the scaler advertises IOSurfaceAcceleratorFormatOut2PlanesPacked42010 and writes 'p420' destinations: three
10-bit samples to a little-endian 32-bit word (luma; CbCr interleaved in the second plane), video range. The first
such transfer logs the planes' layout.

usage: python mk_m2sp420.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, pairs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (rel, s.count(old), old[:70])
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch('iokit/Kernel/arm/LavenderM2Scaler.cpp', [
('''		m2s_num(c, "IOSurfaceAcceleratorFormatOut2Planes422", 1);''', '''		m2s_num(c, "IOSurfaceAcceleratorFormatOut2Planes422", 1);
		m2s_num(c, "IOSurfaceAcceleratorFormatOut2PlanesPacked42010", 1);    /* lavender (mk_m2sp420.py): 'p420' */'''),
('''enum { M2_NONE, M2_YUV420, M2_YUV422, M2_BGRA };''', '''enum { M2_NONE, M2_YUV420, M2_YUV422, M2_BGRA, M2_P420 };

/* lavender (mk_m2sp420.py): sample i of a packed 10-bit row (three to a little-endian 32-bit word) */
static inline void
m2s_put10(uint8_t *row, uint32_t i, uint32_t v)
{
	uint32_t w, sh = (i % 3) * 10;
	memcpy(&w, row + (i / 3) * 4, 4);
	w = (w & ~(0x3ffu << sh)) | ((v & 0x3ffu) << sh);
	memcpy(row + (i / 3) * 4, &w, 4);
}'''),
('''	case 0x42475241: return M2_BGRA;                        /* 'BGRA' */''', '''	case 0x42475241: return M2_BGRA;                        /* 'BGRA' */
	case 0x70343230: return M2_P420;                        /* 'p420' (mk_m2sp420.py): output only */'''),
('''	if (s.kind == M2_NONE || d.kind == M2_NONE ||''', '''	if (s.kind == M2_P420 && d.s != NULL) {
		s.kind = M2_NONE;                       /* (mk_m2sp420.py) not read */
	}
	if (d.kind == M2_P420 && d.s != NULL && d.s->planeCount >= 2) {
		static bool told;
		if (!told) {
			told = true;
			LOG("p420 destination %ux%u: plane 0 %ux%u bpr %u element %u/%u bytes %u, plane 1 %ux%u bpr %u element %u/%u bytes %u",
			    d.s->width, d.s->height, d.s->planes[0].width, d.s->planes[0].height, d.s->planes[0].bytesPerRow,
			    d.s->planes[0].elementWidth, d.s->planes[0].elementHeight, d.s->planes[0].bytesPerElement,
			    d.s->planes[1].width, d.s->planes[1].height, d.s->planes[1].bytesPerRow, d.s->planes[1].elementWidth,
			    d.s->planes[1].elementHeight, d.s->planes[1].bytesPerElement);
		}
	}
	if (s.kind == M2_NONE || d.kind == M2_NONE ||'''),
('''				uint32_t cy = d.kind == M2_YUV420 ? y / 2 : y;''', '''				uint32_t cy = d.kind == M2_YUV420 || d.kind == M2_P420 ? y / 2 : y;'''),
('''				yrow[x] = (uint8_t)Y;
				if (cline && crow != NULL && (x & 1) == 0) {''', '''				if (d.kind == M2_P420) {        /* (mk_m2sp420.py) 10 bits: the 8 shifted up */
					m2s_put10(yrow, x, (uint32_t)Y << 2);
					if (cline && crow != NULL && (x & 1) == 0) {
						m2s_put10(crow, x, (uint32_t)U << 2);
						m2s_put10(crow, x + 1, (uint32_t)V << 2);
					}
					continue;
				}
				yrow[x] = (uint8_t)Y;
				if (cline && crow != NULL && (x & 1) == 0) {'''),
])
