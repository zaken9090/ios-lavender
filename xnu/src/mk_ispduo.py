"""lavender: Portrait's second view (patch 1553).

A depth map needs two views. The telephoto's is the middle half of the main camera's picture (patch 1550); the wide one then must come
from the other lens: the second rear camera (patch 1549). While both channels run (and lv_cam_duo is not 0), channel 0 gets the second
camera's picture: developed plainly (black level, the main camera's white balance, its gamma), then the part that the main camera sees
is brought to the size iOS asked for. Nobody looks at it: iOS shows the telephoto's. The main camera's picture goes to a buffer of
our own; the telephoto's is cut from it.
lv_cam_duo: 0 off, else 1; lv_cam_dx, lv_cam_dy (+512): where the main's centre is in the second picture for far things, pixels.

usage: python mk_ispduo.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:90])
    s = s.replace(a, b)


sub('''/* lavender (mk_isptele.py): the telephoto's frame beside''', '''/* lavender (mk_ispduo.py): the second rear camera's picture as the wide view */
extern "C" uint32_t lv_cam2_frame(uint64_t *pa, const uint8_t **raw, uint32_t *w, uint32_t *h, uint32_t *stride);
extern "C" void lv_cam2_want(uint32_t on);
#define DUO_W   648u
#define DUO_H   486u
static uint32_t s_duo_x = 512, s_duo_y = 512 + 13, s_duo_n;
static uint8_t *s_duo_pic;      /* DUO_W x DUO_H, 4:2:0 */

static bool
isp_duo_fill(SweetSurface *d)
{
	uint64_t pa = 0;
	const uint8_t *raw = NULL;
	uint32_t rw = 0, rh = 0, rs = 0;
	uint8_t *dv = (uint8_t *)d->kernelAddress();
	if (dv == NULL || d->planeCount < 2 || lv_cam2_frame(&pa, &raw, &rw, &rh, &rs) == 0 || rw < 2 * DUO_W || rh < 2 * DUO_H) {
		return false;
	}
	if (s_duo_pic == NULL) {
		s_duo_pic = (uint8_t *)IOMallocAligned(DUO_W * DUO_H * 3 / 2, 64);
		if (s_duo_pic == NULL) {
			return false;
		}
	}
	/* 8 bits of a sample are enough here; B G / G R */
	static uint8_t lut[3][256];
	static uint32_t lfor[2];
	if (lfor[0] != s_cam_wb_r || lfor[1] != s_cam_wb_b) {
		lfor[0] = s_cam_wb_r;
		lfor[1] = s_cam_wb_b;
		const uint32_t g[3] = { s_cam_wb_r, 256, s_cam_wb_b };
		for (uint32_t c = 0; c < 3; c++) {
			for (uint32_t v = 0; v < 256; v++) {
				const uint32_t o = v > 16 ? ((v - 16) * g[c] * 273) >> 16 : 0;
				lut[c][v] = s_cam_gamma[o > 255 ? 255 : o];
			}
		}
	}
	static uint8_t line[2][2048] __attribute__((aligned(64)));
	uint8_t *yo = s_duo_pic, *co = s_duo_pic + DUO_W * DUO_H;
	for (uint32_t y = 0; y < DUO_H; y++, yo += DUO_W) {
		memcpy(line[0], raw + (uint64_t)(2 * y) * rs, DUO_W / 2 * 5);          /* (the buffer is not cached: whole lines) */
		memcpy(line[1], raw + (uint64_t)(2 * y + 1) * rs, DUO_W / 2 * 5);
		const uint8_t *a = line[0], *b = line[1];
		for (uint32_t x = 0; x < DUO_W; x += 2, a += 5, b += 5) {
			const int32_t b0 = lut[2][a[0]], g0 = (lut[1][a[1]] + lut[1][b[0]]) / 2, r0 = lut[0][b[1]];
			const int32_t b1 = lut[2][a[2]], g1 = (lut[1][a[3]] + lut[1][b[2]]) / 2, r1 = lut[0][b[3]];
			const int32_t y0 = (77 * r0 + 150 * g0 + 29 * b0) >> 8, y1 = (77 * r1 + 150 * g1 + 29 * b1) >> 8;
			yo[x] = (uint8_t)y0;
			yo[x + 1] = (uint8_t)y1;
			if ((y & 1) == 0) {
				co[x] = (uint8_t)MIN(MAX(128 + (((b0 - y0) * 144) >> 8), 0), 255);
				co[x + 1] = (uint8_t)MIN(MAX(128 + (((r0 - y0) * 183) >> 8), 0), 255);
			}
		}
		if ((y & 1) == 0) {
			co += DUO_W;
		}
	}
	/* the main camera sees 0.5413 of its 2000x1500 pixels in the second's 1296x972: 1082x812 */
	const struct sweet_surface_plane *dy = &d->planes[0], *dc = &d->planes[1];
	const uint32_t cw = 540, ch = 406;
	const int32_t x0 = ((int32_t)(DUO_W - cw) + (int32_t)s_duo_x - 512) / 2, y0 = ((int32_t)(DUO_H - ch) + (int32_t)s_duo_y - 512) / 2;
	const uint32_t ux = (uint32_t)MIN(MAX(x0, 0), (int32_t)(DUO_W - cw)) & ~1u, uy = (uint32_t)MIN(MAX(y0, 0), (int32_t)(DUO_H - ch)) & ~1u;
	const uint32_t g[8] = { DUO_W, DUO_W, cw, ch, dy->bytesPerRow, dc->bytesPerRow, dy->width & ~15u, dy->height & ~1u };
	if (!isp_fit(s_duo_pic + uy * DUO_W + ux, s_duo_pic + DUO_W * DUO_H + uy / 2 * DUO_W + ux, dv + dy->offset, dv + dc->offset, g)) {
		return false;
	}
	sweet_dcache_flush((vm_offset_t)(dv + dy->offset), (unsigned)(dc->offset + (uint64_t)dc->bytesPerRow * dc->height - dy->offset));
	sweet_surface_touch(d);
	if (s_duo_n++ % 300 == 0) {
		LOG("t=%u the wide view is the second camera's: %ux%u from %u, %u; %u pictures", isp_ms(), dy->width, dy->height, ux, uy, s_duo_n);
	}
	return true;
}

/* lavender (mk_isptele.py): the telephoto's frame beside''')
# the telephoto's picture is cut from the main camera's before the second camera's takes its place
sub('''		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
		if (s_isp_run == 3) {
			isp_second(fno, now, bi.sid);   /* lavender (mk_isptele.py) */
		}
''', '''		if (s_isp_run == 3) {
			isp_second(fno, now, bi.sid);   /* lavender (mk_isptele.py) */
			SweetSurface *sw = s_duo && s_dep_asked ? sweet_surface_copy(bi.sid) : NULL;
			if (sw != NULL) {               /* (mk_ispduo.py) */
				(void)isp_duo_fill(sw);
			}
			OSSafeReleaseNULL(sw);
		}
		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
''')
sub('''static void
isp_still(const struct isp_buf *bi, const struct isp_buf *bm)
{
''', '''static uint32_t s_duo;          /* lavender (mk_ispduo.py) lv_cam_duo */
static uint32_t s_dep_asked;    /* iOS asked for the depth pools: Portrait; else the wide view stays the main camera's */
static bool isp_duo_fill(SweetSurface *d);

static void
isp_still(const struct isp_buf *bi, const struct isp_buf *bm)
{
	const bool duo = s_duo != 0 && s_dep_asked != 0 && s_isp_run == 3 && bi->pool < ISP_TP;
''')
sub('''		if (s_isp_frames == 2 && s_series.on) {         /* (mk_isphdr.py) */
			const bool first''', '''		if (duo) {
			/* lavender (mk_ispduo.py): the second camera's newest picture */
		} else if (s_isp_frames == 2 && s_series.on) {         /* (mk_isphdr.py) */
			const bool first''')
sub('''		if ((s_isp_frames == 2 ? isp_fill_camera(si) : -1) < 0) {''',
    '''		if (duo ? !isp_duo_fill(si) : (s_isp_frames == 2 ? isp_fill_camera(si) : -1) < 0) {''')
sub('''		LOG("t=%u channel %llu started too",''', '''		lv_cam2_want(s_duo && s_dep_asked);            /* (mk_ispduo.py) */
		LOG("t=%u channel %llu started too",''')
sub('''		s_isp_run &= ~(1u << c);
''', '''		s_isp_run &= ~(1u << c);
		lv_cam2_want(0);                /* (mk_ispduo.py) */
		s_dep_asked = 0;
''')
sub('''	s_isp_run = 0;
	if (s_isp_lock != NULL) {
		/* lavender (mk_ispreturn.py)''', '''	s_isp_run = 0;
	lv_cam2_want(0);                        /* (mk_ispduo.py) */
	s_dep_asked = 0;
	if (s_isp_lock != NULL) {
		/* lavender (mk_ispreturn.py)''')
sub('''	PE_parse_boot_argn("lv_cam_tele", &s_isp_tele, sizeof(s_isp_tele));      /* (mk_isptele.py) */
''', '''	PE_parse_boot_argn("lv_cam_tele", &s_isp_tele, sizeof(s_isp_tele));      /* (mk_isptele.py) */
	s_duo = s_isp_tele;                                                     /* (mk_ispduo.py) */
	PE_parse_boot_argn("lv_cam_duo", &s_duo, sizeof(s_duo));
	PE_parse_boot_argn("lv_cam_dx", &s_duo_x, sizeof(s_duo_x));
	PE_parse_boot_argn("lv_cam_dy", &s_duo_y, sizeof(s_duo_y));
''')
open(p, 'w', newline='\n').write(s)

p = sys.argv[1] + '/bsd/dev/sweet_cam.c'
s = open(p, newline='').read()
sub('''void lv_cam2_cmd(const char *a);
''', '''/* lavender (mk_ispduo.py): the ISP's side wants the second camera */
void lv_cam2_want(uint32_t on);
void
lv_cam2_want(uint32_t on)
{
	c2.want = on != 0;
}

void lv_cam2_cmd(const char *a);
''')
open(p, 'w', newline='\n').write(s)
print('mk_ispduo: ok')
