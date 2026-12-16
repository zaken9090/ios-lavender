"""lavender: the zoomed Video preview's rotation without a call's worth of work per pixel (patch 1477).

Zooming in the Camera's Video mode, M2S scales and rotates each preview frame (m2s_scale420, xnu 1472) in ~32 ms
spread over the caller and 4 Silver threads - at the 33 ms frame budget, so 1-2 frames a second were dropped while
zoomed (runs zm1217a-b; more threads did not help, zt1217a-d: the Silver cores are busy with the ISP too). In a
90/270-degree rotation the source column is the same all along a destination row, so its place and horizontal
weight are now worked out once a row, and the horizontal blend of the two source rows is kept while the source row
does not change (zoomed in, neighbouring destination pixels share it). The same pixels (bit-exact on the host test,
dump/_m2sscaletest.c), fewer loads and multiplies. Boot-arg lv_m2s_col=0: the general loop.

usage: python mk_m2scol.py FILE [FILE...]  (the kernel's LavenderM2Scaler.cpp, or the host test's copy)
"""
import sys

OLD = '''				for (uint32_t i = ti; i < end; i++, fx += gx, fy += gy) {
					uint32_t px = fx > 0 ? (uint32_t)fx : 0, py = fy > 0 ? (uint32_t)fy : 0;'''
NEW = '''				uint32_t cpx = fx > 0 ? (uint32_t)fx : 0, cx = (cpx >> 16) < sw ? (cpx >> 16) : sw - 1;
				if (s_m2s_col && gx == 0 && conv == 0 && !nearest && cx + 1 < sw) {
					/* (mk_m2scol.py) the source column fixed along the row: its weight once, a blend per source row */
					const int ax = (int)((cpx >> 8) & 0xff), bx = 256 - ax;
					const uint8_t *cb = sC + (cx / 2) * 2;
					uint32_t last = 0xffffffffu;
					int c0 = 0, c1 = 0;
					for (uint32_t i = ti; i < end; i++, fy += gy) {
						uint32_t py = fy > 0 ? (uint32_t)fy : 0, yy = py >> 16;
						yy = yy < sh ? yy : sh - 1;
						const uint8_t *yr = sY + (uint64_t)yy * sbpr;
						int Y;
						if (yy + 1 >= sh) {
							Y = yr[cx];
						} else {
							if (yy != last) {
								c0 = yr[cx] * bx + yr[cx + 1] * ax;
								c1 = yr[cx + sbpr] * bx + yr[cx + 1 + sbpr] * ax;
								last = yy;
							}
							int ay = (int)((py >> 8) & 0xff);
							Y = (c0 * (256 - ay) + c1 * ay) >> 16;
						}
						uint32_t X = dx + i;
						yrow[X] = (uint8_t)Y;
						if (crow != NULL && (X & 1) == 0) {
							uint32_t cyy = yy / 2 < sch ? yy / 2 : sch - 1;
							const uint8_t *cr = cb + (uint64_t)cyy * cbpr;
							crow[X] = cr[0];
							crow[X + 1] = cr[1];
						}
					}
					continue;
				}
				for (uint32_t i = ti; i < end; i++, fx += gx, fy += gy) {
					uint32_t px = fx > 0 ? (uint32_t)fx : 0, py = fy > 0 ? (uint32_t)fy : 0;'''
for p in sys.argv[1:]:
    s = open(p, newline='').read()
    assert s.count(OLD) == 1, p
    s = s.replace(OLD, NEW)
    o = 'static uint32_t s_m2s_scale = 1;        /* lv_m2s_scale=0: the per-pixel loop */'
    assert s.count(o) == 1, p
    s = s.replace(o, o + '\nstatic uint32_t s_m2s_col = 1;          /* (mk_m2scol.py) lv_m2s_col */')
    o = '''	PE_parse_boot_argn("lv_m2s_scale", &s_m2s_scale, sizeof(s_m2s_scale));     /* (mk_m2sscale.py) */'''
    if o in s:
        s = s.replace(o, o + '''
	PE_parse_boot_argn("lv_m2s_col", &s_m2s_col, sizeof(s_m2s_col));   /* (mk_m2scol.py) */''')
    open(p, 'w', newline='\n').write(s)
print('mk_m2scol: ok')
