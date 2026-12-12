"""lavender: two-plane 4:2:0 display layers in the copy path (patch 1401).

The iOS camera preview does not go through CoreAnimation's composition: backboardd hands the rotated preview buffer
('420f', 1128x1504, scaled into 1125x1500) to the display as its own layer under the UI layer, as on a real D22 whose
display engine scans YUV out and blends the layers. SweetFramebuffer's copy path took 32-bit layers only and copied
them without blending, so the preview stayed black behind the UI's transparent hole (with an alert on screen CA
composes everything into one layer and the preview showed, blurred by the alert).

Now (fit path, sweetfb_fit=1): two-plane 420f / 420v layers are drawn first, YCbCr -> BGRA (BT.601, full or video range),
nearest-neighbour scaled from rect a to rect b; the 32-bit layers then go over them with source-over blending of
their premultiplied alpha (only when such a layer was drawn; otherwise the plain copy as before).

Swaps: the record's +0x104 mask names only the layers a swap changes (an id of 0 turns a layer off); the others keep
their surface. The preview layer comes in a few swaps a second and the UI layer in the rest, so each swap alone
showed the UI's transparent hole over nothing. Boot-arg lv_fb_keeplayers=0: each swap alone, as before.

usage: python mk_fbyuv.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s = open(path, newline='').read()


def sub(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:70], s.count(old))
    s = s.replace(old, new)


# the 32-bit copy: optionally source-over (premultiplied alpha) onto what is there
sub('''    const uint8_t *src, uint32_t srcRowBytes, uint64_t srcLen, uint32_t srcW, uint32_t srcH,
    int32_t sx, int32_t sy, int32_t dx, int32_t dy, int32_t w, int32_t h)
{
	static uint16_t col[2048];''', '''    const uint8_t *src, uint32_t srcRowBytes, uint64_t srcLen, uint32_t srcW, uint32_t srcH,
    int32_t sx, int32_t sy, int32_t dx, int32_t dy, int32_t w, int32_t h, bool over = false)
{
	static uint16_t col[2048];''')

sub('''		const uint32_t *srow = (const uint32_t *)(src + (uint64_t)(sy + (int32_t)ly - dy) * srcRowBytes);
		uint32_t *drow = (uint32_t *)(dst + (uint64_t)py * dstRowBytes);
		for (uint32_t px = px0; px < px1; px++) {
			drow[px] = srow[sx + (int32_t)col[px] - dx];
		}
	}
}
''', '''		const uint32_t *srow = (const uint32_t *)(src + (uint64_t)(sy + (int32_t)ly - dy) * srcRowBytes);
		uint32_t *drow = (uint32_t *)(dst + (uint64_t)py * dstRowBytes);
		/*
		 * (mk_fbyuv.py) the row into cached memory first: GPU pool surfaces are write-combined, a 32-bit read each
		 * pixel took ~1 s a frame for a full-screen layer; one memcpy per row streams it.
		 */
		static uint32_t line[4096];
		if (w <= 4096) {
			memcpy(line, srow + sx, (size_t)w * 4);
			srow = line - sx;
		}
		if (!over) {
			for (uint32_t px = px0; px < px1; px++) {
				drow[px] = srow[sx + (int32_t)col[px] - dx];
			}
			continue;
		}
		for (uint32_t px = px0; px < px1; px++) {      /* (mk_fbyuv.py) over a layer drawn before */
			uint32_t v = srow[sx + (int32_t)col[px] - dx], a = v >> 24;
			if (a == 255) {
				drow[px] = v;
			} else if (a != 0 || (v & 0xffffffu) != 0) {
				uint32_t d = drow[px], k = 255 - a;
				uint32_t rb = ((d & 0xff00ffu) * k + 0x800080u) >> 8 & 0xff00ffu, g = ((d & 0xff00u) * k + 0x8000u) >> 8 & 0xff00u;
				drow[px] = 0xff000000u | ((v & 0xff00ffu) + rb > 0xff00ffu ? 0xff00ffu : (v & 0xff00ffu) + rb) |
				    ((v & 0xff00u) + g > 0xff00u ? 0xff00u : (v & 0xff00u) + g);
			}
		}
	}
}

static uint32_t lv_swap_masks[4];        /* (mk_fbyuv.py) swaps by layer mask: 2, 4, 6, other */

/*
 * lavender (mk_fbyuv.py): a two-plane 4:2:0 layer (the camera preview) from source rect (sx, sy, sw, sh) into
 * logical rect (dx, dy, dw, dh) of the panel buffer, nearest neighbour, YCbCr BT.601 -> BGRA.
 */
static void
sweet_fit_yuv(uint8_t *dst, uint32_t dstRowBytes, uint32_t pw, uint32_t ph, uint32_t lw, uint32_t lh,
    const uint8_t *yb, uint32_t yRow, const uint8_t *cb, uint32_t cRow, uint32_t srcW, uint32_t srcH, bool full,
    int32_t sx, int32_t sy, int32_t sw, int32_t sh, int32_t dx, int32_t dy, int32_t dw, int32_t dh)
{
	static uint32_t col[2048];
	if (pw > 2048 || lw == 0 || lh == 0 || pw == 0 || ph == 0 || dw <= 0 || dh <= 0) {
		return;
	}
	sx = sx < 0 ? 0 : sx;
	sy = sy < 0 ? 0 : sy;
	if (sw <= 0 || sw > (int32_t)srcW - sx) {
		sw = (int32_t)srcW - sx;
	}
	if (sh <= 0 || sh > (int32_t)srcH - sy) {
		sh = (int32_t)srcH - sy;
	}
	if (sw <= 0 || sh <= 0) {
		return;
	}
	int64_t px0 = ((int64_t)dx * pw + lw - 1) / lw, px1 = ((int64_t)(dx + dw) * pw + lw - 1) / lw;
	int64_t py0 = ((int64_t)dy * ph + lh - 1) / lh, py1 = ((int64_t)(dy + dh) * ph + lh - 1) / lh;
	px0 = px0 < 0 ? 0 : px0;
	py0 = py0 < 0 ? 0 : py0;
	px1 = px1 > (int64_t)pw ? pw : px1;
	py1 = py1 > (int64_t)ph ? ph : py1;
	for (int64_t px = px0; px < px1; px++) {
		int64_t lx = px * lw / pw, u = sx + (lx - dx) * sw / dw;
		col[px] = (uint32_t)(u < sx ? sx : u >= sx + sw ? sx + sw - 1 : u);
	}
	for (int64_t py = py0; py < py1; py++) {
		int64_t ly = py * lh / ph, v = sy + (ly - dy) * sh / dh;
		v = v < sy ? sy : v >= sy + sh ? sy + sh - 1 : v;
		const uint8_t *yr = yb + (uint64_t)v * yRow, *cr = cb + (uint64_t)(v / 2) * cRow;
		static uint8_t yl[4096], cl[4096];      /* (rows into cached memory first, as above) */
		if ((uint32_t)(sx + sw) <= sizeof(yl) && ((uint32_t)(sx + sw) | 1u) < sizeof(cl)) {
			memcpy(yl + sx, yr + sx, (size_t)sw);
			memcpy(cl + (sx & ~1), cr + (sx & ~1), (size_t)(sw + 2) & ~(size_t)1);
			yr = yl;
			cr = cl;
		}
		uint32_t *drow = (uint32_t *)(dst + (uint64_t)py * dstRowBytes);
		for (int64_t px = px0; px < px1; px++) {
			uint32_t x = col[px];
			int Y = yr[x], U = cr[x & ~1u] - 128, V = cr[x | 1u] - 128, R, G, B;
			if (full) {
				R = Y + ((359 * V) >> 8);
				G = Y - ((88 * U + 183 * V) >> 8);
				B = Y + ((454 * U) >> 8);
			} else {
				Y = ((Y - 16) * 298) >> 8;
				R = Y + ((409 * V) >> 8);
				G = Y - ((100 * U + 208 * V) >> 8);
				B = Y + ((516 * U) >> 8);
			}
			R = R < 0 ? 0 : R > 255 ? 255 : R;
			G = G < 0 ? 0 : G > 255 ? 255 : G;
			B = B < 0 ? 0 : B > 255 ? 255 : B;
			drow[px] = 0xff000000u | (uint32_t)R << 16 | (uint32_t)G << 8 | (uint32_t)B;
		}
	}
}
''')

# the copy path: 4:2:0 layers first, then the 32-bit layers over them
sub('''	for (uint32_t layer = 0; layer < SWEET_FB_LAYERS; layer++) {
		uint32_t id = get32(rec, 0x54 + 4 * layer);
		const uint8_t *a = rec + 0x64 + 16 * layer;''', '''	/* lavender (mk_fbyuv.py): two-plane 4:2:0 layers (the camera preview) under the others */
	bool yuv_under = false;
	uint64_t lv_c0 = mach_absolute_time();
	for (uint32_t layer = 0; layer < SWEET_FB_LAYERS && sweet_fb_fit_on(); layer++) {
		uint32_t id = get32(rec, 0x54 + 4 * layer);
		if (!(mask & (1u << layer)) || id == 0) {
			continue;
		}
		SweetSurface *s = sweet_surface_copy(id);
		if (s == NULL) {
			continue;
		}
		bool full = s->pixelFormat == 0x34323066u, video = s->pixelFormat == 0x34323076u;        /* '420f', '420v' */
		uintptr_t base = (full || video) && s->planeCount == 2 && s->memory != NULL ? s->kernelAddress() : 0;
		if (base != 0 && s->gpuPool && s->scanoutPhys != 0 && s->memory->getLength() < (1ull << 31)) {
			uint8_t *c = (uint8_t *)topaz_gpu_pool_cached(s->scanoutPhys);  /* (the cacheable view, invalidated) */
			if (c != NULL) {
				sweet_dcache_flush((vm_offset_t)c, (unsigned)s->memory->getLength());
				base = (uintptr_t)c;
			}
		}
		uint64_t lv_y0 = mach_absolute_time();
		const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
		uint64_t len = s->memory != NULL ? s->memory->getLength() : 0;
		if (base != 0 && (uint64_t)yp->offset + (uint64_t)yp->bytesPerRow * yp->height <= len &&
		    (uint64_t)cp->offset + (uint64_t)cp->bytesPerRow * cp->height <= len && cp->height * 2 >= yp->height) {
			const uint8_t *a = rec + 0x64 + 16 * layer, *b = rec + 0xc4 + 16 * layer;
			(void)topaz_surface_drawn(s, 100);
			sweet_fit_yuv(dst, fRowBytes, fWidth, fHeight, fLogicalW, fLogicalH, (const uint8_t *)(base + yp->offset),
			    yp->bytesPerRow, (const uint8_t *)(base + cp->offset), cp->bytesPerRow, yp->width, yp->height, full,
			    (int32_t)get32(a, 0), (int32_t)get32(a, 4), (int32_t)get32(a, 8), (int32_t)get32(a, 12),
			    (int32_t)get32(b, 0), (int32_t)get32(b, 4), (int32_t)get32(b, 8), (int32_t)get32(b, 12));
			yuv_under = true;
			lv_yuv_abs += mach_absolute_time() - lv_y0;
			static bool dumped;
			if (!dumped) {      /* (diagnostic) the MDP blocks a hardware composition of this would use */
				dumped = true;
				static const struct { uint32_t pa, n; const char *what; } blk[] = {
					{ 0x0c902000, 0x40, "CTL0" }, { 0x0c945000, 0xc0, "LM0" }, { 0x0c905000, 0x60, "VIG0" },
					{ 0x0c905200, 0x40, "VIG0+200" }, { 0x0c905300, 0x80, "VIG0+300" }, { 0x0c907000, 0x60, "VIG1" },
					{ 0x0c907200, 0x40, "VIG1+200" }, { 0x0c907a00, 0x50, "VIG1+a00" },
				};
				for (uint32_t i = 0; i < sizeof(blk) / sizeof(blk[0]); i++) {
					volatile uint32_t *r = (volatile uint32_t *)ml_io_map(blk[i].pa & ~0xfffu, 0x1000);
					if (r == NULL) {
						continue;
					}
					r += (blk[i].pa & 0xfffu) / 4;
					for (uint32_t o = 0; o < blk[i].n; o += 32) {
						IOLog("LV MDP %s +%#x: %08x %08x %08x %08x %08x %08x %08x %08x\\n", blk[i].what, o, r[o / 4], r[o / 4 + 1],
						    r[o / 4 + 2], r[o / 4 + 3], r[o / 4 + 4], r[o / 4 + 5], r[o / 4 + 6], r[o / 4 + 7]);
					}
				}
			}
			lv_copy_drawn++;
		}
		static uint32_t said;
		if (said < 6 && (full || video)) {
			said++;
			uint32_t l1 = get32(rec, 0x54 + 4), a1 = 0;
			SweetSurface *u = l1 != 0 ? sweet_surface_copy(l1) : NULL;
			uintptr_t ub = u != NULL && u->bytesPerElement == 4 ? u->kernelAddress() : 0;
			if (ub != 0 && u->memory != NULL && (uint64_t)u->offset + (uint64_t)(u->height / 2) * u->bytesPerRow + u->width * 2 + 4 <=
			    u->memory->getLength()) {
				a1 = *(const uint32_t *)(ub + u->offset + (uint64_t)(u->height / 2) * u->bytesPerRow + (u->width / 2) * 4);
			}
			OSSafeReleaseNULL(u);
			IOLog("SWEET FB: 4:2:0 layer %u surface %u: planes %u, base %s, memory %llu, Y %ux%u bpr %u at %u, C %ux%u bpr %u at %u: "
			    "%s; layer 1 surface %u centre 0x%08x\\n", layer, id, s->planeCount, base ? "yes" : "no", len, yp->width, yp->height,
			    yp->bytesPerRow, yp->offset, cp->width, cp->height, cp->bytesPerRow, cp->offset, yuv_under ? "drawn" : "NOT drawn", l1, a1);
		}
		s->release();
	}

	for (uint32_t layer = 0; layer < SWEET_FB_LAYERS; layer++) {
		uint32_t id = get32(rec, 0x54 + 4 * layer);
		const uint8_t *a = rec + 0x64 + 16 * layer;''')

sub('''			    s->width, s->height, sx, sy, dx, dy, w, h);
			lv_copy_drawn++;''', '''			    s->width, s->height, sx, sy, dx, dy, w, h, yuv_under);
			lv_copy_drawn++;''')

# time of the composition, now and then
sub('''	if (lv_copy_drawn == 0) {
		/* lavender (mk_blankkeep.py)''', '''	{
		static uint32_t composed;
		static uint64_t composed_abs;
		composed_abs += mach_absolute_time() - lv_c0;
		if (++composed % 60 == 0) {
			uint64_t ns = 0;
			absolutetime_to_nanoseconds(composed_abs, &ns);
			uint64_t yns = 0;
			absolutetime_to_nanoseconds(lv_yuv_abs, &yns);
			lv_yuv_abs = 0;
			IOLog("SWEET FB: %u frames composed the copy way, %llu us each (4:2:0 %llu us)%s; swap masks 2:%u 4:%u 6:%u other:%u\\n", composed,
			    ns / 1000 / 60, yns / 1000 / 60, yuv_under ? " (a 4:2:0 layer under)" : "", lv_swap_masks[0], lv_swap_masks[1], lv_swap_masks[2],
			    lv_swap_masks[3]);
			composed_abs = 0;
			lv_swap_masks[0] = lv_swap_masks[1] = lv_swap_masks[2] = lv_swap_masks[3] = 0;
		}
	}
	if (lv_copy_drawn == 0) {
		/* lavender (mk_blankkeep.py)''')

# ---------------------------------------------------------------- TopazAdreno.cpp: a cacheable view of the pool
path2 = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
t = open(path2, newline='').read()
old = '''extern "C" uint64_t topaz_gpu_pool_alloc(uint64_t size, void **va);
'''
assert t.count(old) == 1
t = t.replace(old, '''/*
 * lavender (mk_fbyuv.py): a cacheable kernel view of a pool chunk, for CPU reads of GPU-drawn surfaces after an
 * invalidate (the display's copy path: 32-bit reads through the write-combined view cost ~100 ms a full screen).
 * A descriptor of its own (the cache mode is the descriptor's), mapped once and kept.
 */
static uint8_t *gpu_chunk_cva[GPU_POOL_CHUNKS];
extern "C" void *topaz_gpu_pool_cached(uint64_t pa);
void *
topaz_gpu_pool_cached(uint64_t pa)
{
	if (pa < GPU_POOL_BASE || pa >= GPU_POOL_BASE + GPU_POOL_SIZE) {
		return NULL;
	}
	unsigned c = (unsigned)((pa - GPU_POOL_BASE) / GPU_POOL_CHUNK);
	if (gpu_chunk_cva[c] == NULL) {
		IOMemoryDescriptor *md = IOMemoryDescriptor::withAddressRange(GPU_POOL_BASE + c * GPU_POOL_CHUNK, GPU_POOL_CHUNK,
		    kIODirectionInOut | (kIOCopybackCache << kIOMemoryBufferCacheShift), TASK_NULL);
		IOMemoryMap *map = md != NULL ? md->map(kIOMapCopybackCache) : NULL;
		if (map == NULL) {
			OSSafeReleaseNULL(md);
			return NULL;
		}
		gpu_chunk_cva[c] = (uint8_t *)map->getVirtualAddress();     /* (kept for good, with md) */
		IOLog("LVGPU pool chunk %u: a cacheable view at %p for CPU reads\\n", c, gpu_chunk_cva[c]);
	}
	return gpu_chunk_cva[c] + (pa - GPU_POOL_BASE - c * GPU_POOL_CHUNK);
}

extern "C" uint64_t topaz_gpu_pool_alloc(uint64_t size, void **va);
''')
open(path2, 'w', newline='').write(t)

# the copy path reads GPU pool layers through it
sub('''extern "C" int sweet_console_muted;     /* osfmk/console/serial_console.c */''',
    '''extern "C" int sweet_console_muted;     /* osfmk/console/serial_console.c */
extern "C" void *topaz_gpu_pool_cached(uint64_t pa);   /* (mk_fbyuv.py) TopazAdreno.cpp */
extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);''')
sub('''		if (sweet_fb_fit_on() && src != 0 && bpe == 4 && s->elementWidth == 1 && s->elementHeight == 1 &&
		    s->memory != NULL && s->offset < s->memory->getLength()) {''', '''		/* lavender (mk_fbyuv.py): a GPU pool layer read through the cacheable view, invalidated first (lv_fb_cachedread=0: no) */
		static int cachedRead = -1;
		if (cachedRead < 0) {
			cachedRead = 1;
			PE_parse_boot_argn("lv_fb_cachedread", &cachedRead, sizeof(cachedRead));
		}
		if (cachedRead && sweet_fb_fit_on() && src != 0 && s->gpuPool && s->scanoutPhys != 0 && s->memory != NULL) {
			uint8_t *c = (uint8_t *)topaz_gpu_pool_cached(s->scanoutPhys);
			uint64_t n = (uint64_t)s->bytesPerRow * s->height;
			if (c != NULL && s->offset + n <= s->memory->getLength() && n < (1ull << 31)) {
				sweet_dcache_flush((vm_offset_t)(c + s->offset), (unsigned)n);
				src = (uintptr_t)c;
			}
		}
		if (sweet_fb_fit_on() && src != 0 && bpe == 4 && s->elementWidth == 1 && s->elementHeight == 1 &&
		    s->memory != NULL && s->offset < s->memory->getLength()) {''')

# the 32-bit layers over a 4:2:0 one: kept scaled in a cached buffer, read again only when a swap names them
sub('''static uint32_t lv_swap_masks[4];        /* (mk_fbyuv.py) swaps by layer mask: 2, 4, 6, other */''',
    '''static uint32_t lv_swap_masks[4];        /* (mk_fbyuv.py) swaps by layer mask: 2, 4, 6, other */
static uint64_t lv_yuv_abs;                /* (mk_fbyuv.py) time in the 4:2:0 layers */
static volatile uint32_t lv_layers_named;  /* (mk_fbyuv.py) layers named by swaps since the last composition */
static uint32_t *lv_ui_cache;              /* (mk_fbyuv.py) the panel-sized 32-bit layers, scaled, premultiplied */
static uint32_t lv_ui_cache_id[4], lv_ui_cache_bytes;   /* (SWEET_FB_LAYERS) */

/* (mk_fbyuv.py) src over dst, premultiplied alpha, the whole panel */
static void
sweet_blend_over(uint8_t *dst, uint32_t dstRowBytes, const uint32_t *src, uint32_t pw, uint32_t ph)
{
	for (uint32_t py = 0; py < ph; py++) {
		const uint32_t *srow = src + (uint64_t)py * pw;
		uint32_t *drow = (uint32_t *)(dst + (uint64_t)py * dstRowBytes);
		for (uint32_t px = 0; px < pw; px++) {
			uint32_t v = srow[px], a = v >> 24;
			if (a == 255) {
				drow[px] = v;
			} else if (v != 0) {
				uint32_t d = drow[px], k = 255 - a;
				uint32_t rb = ((d & 0xff00ffu) * k + 0x800080u) >> 8 & 0xff00ffu, g = ((d & 0xff00u) * k + 0x8000u) >> 8 & 0xff00u;
				drow[px] = 0xff000000u | ((v & 0xff00ffu) + rb > 0xff00ffu ? 0xff00ffu : (v & 0xff00ffu) + rb) |
				    ((v & 0xff00u) + g > 0xff00u ? 0xff00u : (v & 0xff00u) + g);
			}
		}
	}
}''')
sub('''	bool yuv_under = false;
	uint64_t lv_c0 = mach_absolute_time();''', '''	bool yuv_under = false;
	uint64_t lv_c0 = mach_absolute_time();
	uint32_t named = OSBitAndAtomic(0, &lv_layers_named);    /* (taken: what later swaps name counts for the next) */''')
sub('''		/* lavender (mk_fbyuv.py): a GPU pool layer read through the cacheable view, invalidated first (lv_fb_cachedread=0: no) */''',
    '''		/*
		 * lavender (mk_fbyuv.py): over a 4:2:0 layer the first 32-bit layer comes from a cached, scaled copy; it is read
		 * again only when a swap names it or its surface changes (the preview alone changes most frames).
		 */
		static int uiCache = -1;
		if (uiCache < 0) {
			uiCache = 1;
			PE_parse_boot_argn("lv_fb_uicache", &uiCache, sizeof(uiCache));
		}
		if (uiCache && yuv_under && !ui_cached_done && sweet_fb_fit_on() && src != 0 && bpe == 4 && s->elementWidth == 1 &&
		    s->elementHeight == 1 && s->memory != NULL && s->offset < s->memory->getLength()) {
			uint64_t need = (uint64_t)fWidth * fHeight * 4;
			if (lv_ui_cache == NULL && need <= (64ull << 20)) {
				lv_ui_cache = (uint32_t *)IOMallocData((vm_size_t)need);
				lv_ui_cache_bytes = lv_ui_cache != NULL ? (uint32_t)need : 0;
				bzero(lv_ui_cache_id, sizeof(lv_ui_cache_id));
			}
			if (lv_ui_cache != NULL && lv_ui_cache_bytes == need) {
				if ((named & (1u << layer)) || lv_ui_cache_id[layer] != id) {
					uintptr_t from = src;
					uint8_t *c = s->gpuPool && s->scanoutPhys != 0 ? (uint8_t *)topaz_gpu_pool_cached(s->scanoutPhys) : NULL;
					uint64_t n = (uint64_t)s->bytesPerRow * s->height;
					if (c != NULL && s->offset + n <= s->memory->getLength() && n < (1ull << 31)) {
						sweet_dcache_flush((vm_offset_t)(c + s->offset), (unsigned)n);
						from = (uintptr_t)c;
					}
					bzero(lv_ui_cache, (size_t)need);
					sweet_fit_copy((uint8_t *)lv_ui_cache, fWidth * 4, fWidth, fHeight, fLogicalW, fLogicalH,
					    (const uint8_t *)(from + s->offset), s->bytesPerRow, s->memory->getLength() - s->offset,
					    s->width, s->height, sx, sy, dx, dy, w, h);
					bzero(lv_ui_cache_id, sizeof(lv_ui_cache_id));
					lv_ui_cache_id[layer] = id;
				}
				sweet_blend_over(dst, fRowBytes, lv_ui_cache, fWidth, fHeight);
				ui_cached_done = true;
				lv_copy_drawn++;
				s->release();
				continue;
			}
		}
		/* lavender (mk_fbyuv.py): a GPU pool layer read through the cacheable view, invalidated first (lv_fb_cachedread=0: no) */''')
sub('''	uint32_t named = OSBitAndAtomic(0, &lv_layers_named);    /* (taken: what later swaps name counts for the next) */''',
    '''	uint32_t named = OSBitAndAtomic(0, &lv_layers_named);    /* (taken: what later swaps name counts for the next) */
	bool ui_cached_done = false;''')

# a swap names only the layers it changes: the others keep their surface (as Apple's display coprocessor does)
sub('''void
AppleCLCD::swap(const uint8_t *rec)
{''', '''void
AppleCLCD::swap(const uint8_t *rec)
{
	/*
	 * lavender (mk_fbyuv.py): the +0x104 mask names the layers this swap changes (a surface id of 0 turns one off); a
	 * layer it does not name keeps what it showed. The camera preview layer comes in a few swaps a second, the UI
	 * layer in the others. Boot-arg lv_fb_keeplayers=0: each swap alone, as before.
	 */
	static uint8_t keptRec[SWEET_FB_SWAP_REC_SIZE];
	static uint32_t keptMask;
	static int keepLayers = -1;
	uint8_t mergedRec[SWEET_FB_SWAP_REC_SIZE];
	if (keepLayers < 0) {
		keepLayers = 1;
		PE_parse_boot_argn("lv_fb_keeplayers", &keepLayers, sizeof(keepLayers));
	}
	if (keepLayers != 0) {
		uint32_t m = get32(rec, 0x104);
		lv_swap_masks[m == 2 ? 0 : m == 4 ? 1 : m == 6 ? 2 : 3]++;
		(void)OSBitOrAtomic(m, &lv_layers_named);
		memcpy(mergedRec, rec, sizeof(mergedRec));
		for (uint32_t i = 0; i < 4 && i < SWEET_FB_LAYERS; i++) {
			static const uint32_t field[5][2] = { { 0x54, 4 }, { 0x64, 16 }, { 0xa4, 4 }, { 0xb4, 4 }, { 0xc4, 16 } };
			uint8_t *to = (m & (1u << i)) ? keptRec : mergedRec;
			const uint8_t *from = (m & (1u << i)) ? rec : keptRec;
			for (uint32_t f = 0; f < 5; f++) {
				memcpy(to + field[f][0] + field[f][1] * i, from + field[f][0] + field[f][1] * i, field[f][1]);
			}
			if (m & (1u << i)) {
				keptMask = get32(rec, 0x54 + 4 * i) != 0 ? keptMask | (1u << i) : keptMask & ~(1u << i);
			}
		}
		memcpy(&mergedRec[0x104], &keptMask, sizeof(keptMask));
		rec = mergedRec;
	}''')

open(path, 'w', newline='').write(s)
print('mk_fbyuv: ok')
