"""lavender: DIAG lv:still: the last photo's luma to the host. usage: python mk_shotdiag.py XNU_TREE"""
import sys
tree = sys.argv[1]
def patch(path, old, new):
    s = open(path, newline='').read(); assert s.count(old) == 1, (path, old[:60], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))
I = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'; U = f'{tree}/bsd/dev/sweet_usb.c'
patch(I, '''/* (mk_ispstill.py) a still: the camera''', '''extern "C" void lv_usb_shot_raw(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);
static uint32_t s_dy_w, s_dy_h;
static void
isp_diag_y(SweetSurface *s)                     /* DIAG: the luma into the 16 MB of the raw frame */
{
	static uint8_t *d;
	const struct sweet_surface_plane *yp = &s->planes[0];
	if (d == NULL) {
		IOMemoryDescriptor *md = IOMemoryDescriptor::withAddressRange(0xB1000000ull, 16u << 20,
		    kIODirectionInOut | (kIOCopybackCache << kIOMemoryBufferCacheShift), TASK_NULL);
		IOMemoryMap *map = md != NULL ? md->map(kIOMapCopybackCache) : NULL;
		d = map != NULL ? (uint8_t *)map->getVirtualAddress() : NULL;
	}
	if (d == NULL || (uint64_t)yp->width * yp->height > (16u << 20)) {
		return;
	}
	for (uint32_t y = 0; y < yp->height; y++) {
		memcpy(d + (uint64_t)y * yp->width, (uint8_t *)s->kernelAddress() + yp->offset + (uint64_t)y * yp->bytesPerRow, yp->width);
	}
	s_dy_w = yp->width;
	s_dy_h = yp->height;
	sweet_dcache_flush((vm_offset_t)d, s_dy_w * s_dy_h);
}
extern "C" void lv_still_send(void);
extern "C" void
lv_still_send(void)
{
	LOG("still: luma %ux%u", s_dy_w, s_dy_h);
	if (s_dy_w != 0) {
		lv_usb_shot_raw(0xB1000000ull, s_dy_w, s_dy_h, s_dy_w);
	}
}

/* (mk_ispstill.py) a still: the camera''')
patch(I, '''		if (s_shot.raw != NULL) {
			s_shot.raw = NULL;''', '''		if (w > 2560) {
			isp_diag_y(si);
		}
		if (s_shot.raw != NULL) {
			s_shot.raw = NULL;''')
patch(U, '''	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''', '''	} else if (strncmp(cmd, "lv:still", 8) == 0) {
		extern void lv_still_send(void);          /* DIAG */
		lv_still_send();
	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''')
patch(I, '''			LOG("t=%u series of %u: %d''', '''			int tev = 0;
			if (PE_parse_boot_argn("lv_series_test", &tev, sizeof(tev)) && tev) {   /* DIAG */
				static const int32_t te[5] = { 0, -512, 256, -256, 0 };
				for (uint32_t i = 0; i <= n && i < 5; i++) {
					s_series.ev[i] = te[i];
				}
			}
			LOG("t=%u series of %u: %d''')
print("ok")
