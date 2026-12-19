"""lavender: less CPU work for a frame the hardware ISP made.

The conversion took 12..17 ms of a 60 frames/s video's 16.7 ms. Two parts of it were for nothing:
- the statistics (exposure, white balance, sharpness) at every frame, while exposure is set at every fourth and the focus looks
  30 times a second: above 30 frames/s every second frame now does without them;
- the whole raw frame (3.75 MB) taken out of the caches: the statistics read two lines of eight, only those now.

usage: python mk_isplean.py XNU_TREE (after mk_isphdr.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


I = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'

patch(I, '''	if (cview != NULL && (uint64_t)rs * rh <= (4u << 20)) {
		sweet_dcache_flush((vm_offset_t)cview, (unsigned)((uint64_t)rs * rh));
		raw = cview;
	}
''', '''	bool stale = false;                     /* (mk_isplean.py) the caches may have an older frame's lines */
	if (cview != NULL && (uint64_t)rs * rh <= (4u << 20)) {
		raw = cview;
		stale = true;
		if (s_shot.raw != NULL) {
			sweet_dcache_flush((vm_offset_t)raw, (unsigned)((uint64_t)rs * rh));
		}
	}
''')
patch(I, '''	uint32_t workers = hw ? 0 : s_band_threads;
''', '''	if (!hw && stale && !shot) {            /* (mk_isplean.py) the CPU converts: the whole raw frame */
		sweet_dcache_flush((vm_offset_t)raw, (unsigned)((uint64_t)rs * rh));
	}
	uint32_t workers = hw ? 0 : s_band_threads;
''')
patch(I, '''	const bool learn = !shot && !s_series.on;
''', '''	const bool learn = !shot && !s_series.on && !(hw && s_vfe_lazy);
''')
patch(I, '''	uint64_t gsum = 0, gn = 0, wr = 0, wg = 0, wb = 0, wn = 0, nr = 0, ng = 0, nb = 0, nn = 0;
	const int64_t awr = s_cam_wb_r, awb = s_cam_wb_b;
	for (uint32_t ry = ry0; ry + 1 < ry0 + rhu && ry + 1 < rh; ry += 8) {
		const uint8_t *r0 = raw + (uint64_t)ry * rs, *r1 = r0 + rs;
''', '''	uint64_t gsum = 0, gn = 0, wr = 0, wg = 0, wb = 0, wn = 0, nr = 0, ng = 0, nb = 0, nn = 0;
	const int64_t awr = s_cam_wb_r, awb = s_cam_wb_b;
	/* lavender (mk_isplean.py): not for every second frame of a fast video: s_band_out[0] keeps the last one's */
	static uint32_t lw, lh;
	s_vfe_lazy = pipe && (s_isp_fno & 1) != 0 && lw == W && lh == H;
	lw = W;
	lh = H;
	if (!s_vfe_lazy) {
	for (uint32_t ry = ry0; ry + 1 < ry0 + rhu && ry + 1 < rh; ry += 8) {
		const uint8_t *r0 = raw + (uint64_t)ry * rs, *r1 = r0 + rs;
		sweet_dcache_flush((vm_offset_t)r0, 2 * rs);
''')
patch(I, '''	s_band_out[0].nb = nb;
	s_band_out[0].nn = nn * 16;
	if (pipe ?''', '''	s_band_out[0].nb = nb;
	s_band_out[0].nn = nn * 16;
	}
	if (pipe ?''')
patch(I, '''static bool
isp_vfe_fill(const uint8_t *raw,''', '''static bool s_vfe_lazy;                 /* (mk_isplean.py) the last picture came without new statistics */

static bool
isp_vfe_fill(const uint8_t *raw,''')
print("ok")
