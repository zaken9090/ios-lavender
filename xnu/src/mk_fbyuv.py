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

# ---------------------------------------------------------------- the camera preview composed by the MDP (lv_fb_hwcam)
sub("""void
AppleCLCD::swap(const uint8_t *rec)
{""", """/*
 * lavender (mk_fbyuv.py): a frame of two layers - a two-plane 4:2:0 one (the camera preview) under a 32-bit one (the
 * UI, premultiplied) - is composed by the MDP: the 4:2:0 surface goes to pipe VIG1 (its 10-bit CSC to RGB, its QSEED3
 * scaler), staged at the base of layer mixer 0, and VIG0 (the UI, as for a direct frame) blends over it with its own
 * alpha. No CPU pass at all; boot-arg lv_fb_hwcam=0: the CPU path (sweet_fit_yuv). The registers are those of the
 * MDSS 3.2 SSPP / LM / CTL blocks (the ABL leaves VIG0 staged over the border colour, VIG1 unused).
 */
static int lv_hwcam = -1;
static bool lv_cam_on, lv_cam_want;
static uint32_t lv_flush_bits = 0x20001;        /* CTL0 flush: VIG0 + CTL; with the camera also VIG1 + LM0 */
static volatile uint32_t *lv_vig1, *lv_lm0;
static uint32_t lv_layer0_saved, lv_blend_saved, lv_lmop_saved, lv_blend_off, lv_cam_frames;

static bool
lv_hwcam_enabled(void)
{
	if (lv_hwcam < 0) {
		lv_hwcam = 1;
		PE_parse_boot_argn("lv_fb_hwcam", &lv_hwcam, sizeof(lv_hwcam));
	}
	return lv_hwcam != 0;
}

static bool
lv_cam_surface(SweetSurface *s)
{
	return s != NULL && (s->pixelFormat == 0x34323066u || s->pixelFormat == 0x34323076u) && s->planeCount == 2 &&
	       s->gpuPool && s->scanoutPhys != 0;
}

/* VIG1 + the mixer for the 4:2:0 surface s, source rect a and logical rect b (swap record) */
static bool
lv_cam_program(volatile uint32_t *ctl0, SweetSurface *s, const uint8_t *a, const uint8_t *b, uint32_t pw, uint32_t ph,
    uint32_t lw, uint32_t lh)
{
	if (lv_vig1 == NULL) {
		lv_vig1 = (volatile uint32_t *)ml_io_map(0x0c907000, 0x2000);
	}
	if (lv_lm0 == NULL) {
		lv_lm0 = (volatile uint32_t *)ml_io_map(0x0c945000, 0x1000);
	}
	if (lv_vig1 == NULL || lv_lm0 == NULL || ctl0 == NULL || lw == 0 || lh == 0) {
		return false;
	}
	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	int32_t sx = (int32_t)get32(a, 0) & ~1, sy = (int32_t)get32(a, 4) & ~1, sw = (int32_t)get32(a, 8) & ~1, sh = (int32_t)get32(a, 12) & ~1;
	int32_t dx = (int32_t)get32(b, 0), dy = (int32_t)get32(b, 4), dw = (int32_t)get32(b, 8), dh = (int32_t)get32(b, 12);
	if (sx < 0 || sy < 0 || sw <= 0 || sh <= 0 || sx + sw > (int32_t)yp->width || sy + sh > (int32_t)yp->height || dw <= 0 ||
	    dh <= 0 || dx < 0 || dy < 0) {
		return false;
	}
	int64_t ox = (int64_t)dx * pw / lw, oy = (int64_t)dy * ph / lh, ow = (int64_t)dw * pw / lw, oh = (int64_t)dh * ph / lh;
	ow = ox + ow > pw ? pw - ox : ow;
	oh = oy + oh > ph ? ph - oy : oh;
	ow &= ~1ll;
	oh &= ~1ll;
	uint64_t ya = s->scanoutPhys + yp->offset, ca = s->scanoutPhys + cp->offset;
	if (ow <= 0 || oh <= 0 || ca + (uint64_t)cp->bytesPerRow * cp->height >= (1ull << 32) || ((ya | ca) & 0xf) != 0 ||
	    yp->bytesPerRow > 0xffff || cp->bytesPerRow > 0xffff) {
		return false;
	}
	bool full = s->pixelFormat == 0x34323066u;
	volatile uint32_t *v = lv_vig1, *sc = v + 0xa00 / 4, *csc = v + 0x1a00 / 4, *lm = lv_lm0;
	v[0x00 / 4] = ((uint32_t)sh << 16) | (uint32_t)sw;                      /* SRC_SIZE */
	v[0x04 / 4] = (yp->height << 16) | yp->width;                           /* SRC_IMG_SIZE */
	v[0x08 / 4] = ((uint32_t)sy << 16) | (uint32_t)sx;                      /* SRC_XY */
	v[0x0c / 4] = ((uint32_t)oh << 16) | (uint32_t)ow;                      /* OUT_SIZE */
	v[0x10 / 4] = ((uint32_t)oy << 16) | (uint32_t)ox;                      /* OUT_XY */
	v[0x14 / 4] = (uint32_t)ya;                                             /* SRC0_ADDR: Y */
	v[0x18 / 4] = (uint32_t)ca;                                             /* SRC1_ADDR: CbCr */
	v[0x24 / 4] = (cp->bytesPerRow << 16) | yp->bytesPerRow;                /* YSTRIDE0 */
	/* SRC_FORMAT: 4:2:0, pseudo-planar, 8-bit Y/Cb/Cr, two elements, tight, 2 bytes, YUV config; unpack Cb Cr */
	v[0x30 / 4] = (3u << 23) | (2u << 19) | 0x3fu | (1u << 12) | (1u << 17) | (1u << 9) | (1u << 15);
	v[0x34 / 4] = 0x0201;
	v[0x38 / 4] = 1u << 31;                                                 /* SRC_OP_MODE: scaler */
	for (uint32_t pl = 0; pl < 3; pl++) {                                   /* pixel extension: none */
		uint32_t w = pl == 1 ? (uint32_t)sw / 2 : (uint32_t)sw, h = pl == 1 ? (uint32_t)sh / 2 : (uint32_t)sh;
		v[(0x100 + 16 * pl) / 4] = 0;
		v[(0x104 + 16 * pl) / 4] = 0;
		v[(0x108 + 16 * pl) / 4] = (h << 16) | w;
	}
	sc[0x0c / 4] = 0;                                                       /* PHASE_INIT */
	sc[0x10 / 4] = (uint32_t)(((uint64_t)sw << 21) / (uint64_t)ow);         /* PHASE_STEP_Y_H */
	sc[0x14 / 4] = (uint32_t)(((uint64_t)sh << 21) / (uint64_t)oh);         /* PHASE_STEP_Y_V */
	sc[0x18 / 4] = (uint32_t)(((uint64_t)(sw / 2) << 21) / (uint64_t)ow);   /* PHASE_STEP_UV_H */
	sc[0x1c / 4] = (uint32_t)(((uint64_t)(sh / 2) << 21) / (uint64_t)oh);   /* PHASE_STEP_UV_V */
	sc[0x20 / 4] = 0x03040304;                                              /* PRELOAD */
	sc[0x40 / 4] = ((uint32_t)sh << 16) | (uint32_t)sw;                     /* SRC_SIZE_Y_RGB_A */
	sc[0x44 / 4] = ((uint32_t)(sh / 2) << 16) | (uint32_t)(sw / 2);         /* SRC_SIZE_UV */
	sc[0x48 / 4] = ((uint32_t)oh << 16) | (uint32_t)ow;                     /* DST_SIZE */
	sc[0x04 / 4] = 1u | (1u << 12) | (1u << 14) | (3u << 16) | (3u << 24) | (1u << 31);  /* on, YUV, 8-bit, bilinear */
	/* CSC_10: BT.601 full range ('420f') or video range ('420v') to RGB */
	static const uint16_t mfr[9] = { 0x200, 0, 0x2ce, 0x200, 0xff50, 0xfe92, 0x200, 0x38b, 0 };
	static const uint16_t mlr[9] = { 0x254, 0, 0x331, 0x254, 0xff37, 0xfe60, 0x254, 0x409, 0 };
	static const uint16_t lfr[6] = { 0, 0x3ff, 0, 0x3ff, 0, 0x3ff }, llr[6] = { 0x40, 0x3ac, 0x40, 0x3c0, 0x40, 0x3c0 };
	static const uint16_t bfr[3] = { 0, 0xfe00, 0xfe00 }, blr[3] = { 0xffc0, 0xfe00, 0xfe00 };
	const uint16_t *m = full ? mfr : mlr, *l = full ? lfr : llr, *bv = full ? bfr : blr;
	volatile uint32_t *c = csc + 1;                                         /* CSC_10 base (+0x1a04) */
	c[0] = m[0] | (uint32_t)m[1] << 16;
	c[1] = m[2] | (uint32_t)m[3] << 16;
	c[2] = m[4] | (uint32_t)m[5] << 16;
	c[3] = m[6] | (uint32_t)m[7] << 16;
	c[4] = m[8];
	for (uint32_t i = 0; i < 3; i++) {
		c[0x14 / 4 + i] = (uint32_t)l[2 * i] << 16 | l[2 * i + 1];      /* pre clamp */
		c[0x20 / 4 + i] = 0x3ffu;                                       /* post clamp: 0 .. 0x3ff */
		c[0x2c / 4 + i] = bv[i];                                        /* pre bias */
		c[0x38 / 4 + i] = 0;                                            /* post bias */
	}
	csc[0] = (1u << 1) | 1u;                                                /* CSC_10: YCbCr in, on */
	if (!lv_cam_on) {
		lv_layer0_saved = ctl0[0];
		uint32_t st = lv_layer0_saved & 7;                              /* VIG0's stage (1 base, 2 stage 0, ...) */
		if (st < 2 || st > 5) {
			return false;
		}
		lv_blend_off = 0x20 + 0x30 * (st - 2);
		lv_blend_saved = lm[lv_blend_off / 4];
		lv_lmop_saved = lm[0];
		lv_cam_frames = 0;
	}
	uint32_t st = lv_layer0_saved & 7;
	lm[lv_blend_off / 4] = (2u << 8) | (1u << 10);                          /* fg const 0xff, bg = 1 - fg pixel alpha */
	lm[lv_blend_off / 4 + 1] = 0xff;
	lm[lv_blend_off / 4 + 2] = 0;
	lm[0] = lv_lmop_saved | (1u << (st - 2 + 1));                           /* keep the fg alpha of that stage */
	ctl0[0] = (lv_layer0_saved & ~((1u << 24) | (7u << 3))) | (1u << 3);    /* VIG1 at the base, no border */
	__asm__ volatile("dsb sy" ::: "memory");
	if (!lv_cam_on) {
		IOLog("SWEET FB: the MDP composes the camera layer: VIG1 %ux%u at %u,%u of %ux%u -> %lldx%lld at %lld,%lld (%s range)\\n",
		    sw, sh, sx, sy, yp->width, yp->height, ow, oh, ox, oy, full ? "full" : "video");
	}
	lv_cam_on = true;
	lv_flush_bits = 0x20043;
	return true;
}

/* back to VIG0 alone over the border colour */
static void
lv_cam_off(volatile uint32_t *ctl0)
{
	if (!lv_cam_on || ctl0 == NULL || lv_lm0 == NULL) {
		return;
	}
	ctl0[0] = lv_layer0_saved;
	lv_lm0[lv_blend_off / 4] = lv_blend_saved;
	lv_lm0[0] = lv_lmop_saved;
	__asm__ volatile("dsb sy" ::: "memory");
	lv_cam_on = false;
	lv_flush_bits = 0x20043;        /* (once more: the mixer and VIG1 latch the change) */
	IOLog("SWEET FB: the camera layer is off the MDP after %u frames\\n", lv_cam_frames);
}

void
AppleCLCD::swap(const uint8_t *rec)
{""")

# scanFrom: the camera stays only while directPresent asks for it; the flush covers VIG1 + LM0 then
sub("""	scaleSet(fScaleWant);                   /* lavender: only a direct frame of the presented size is scaled */
	fScaleWant = false;""", """	scaleSet(fScaleWant);                   /* lavender: only a direct frame of the presented size is scaled */
	fScaleWant = false;
	if (!lv_cam_want) {
		lv_cam_off(fCtl0);              /* (mk_fbyuv.py) */
	} else {
		lv_cam_frames++;
	}
	if (fVig0 != NULL) {                    /* (mk_fbyuv.py) VIG0's scaler keeps the UI's alpha while the camera is under it */
		volatile uint32_t *op = fVig0 + (0xa00 + 0x04) / 4;
		uint32_t want = lv_cam_want && (*op & 1u) ? (*op | (1u << 10) | (1u << 30)) : (*op & ~((1u << 10) | (1u << 30)));
		if (*op != want) {
			*op = want;
		}
	}
	lv_cam_want = false;""")
sub("""		fCtl0[0x18 / 4] = 0x20001;      /* flush VIG0 + CTL: latched at the next vsync */""",
    """		fCtl0[0x18 / 4] = lv_flush_bits;        /* flush VIG0 + CTL (+ VIG1 + LM0, mk_fbyuv.py): latched at the next vsync */
		lv_flush_bits = lv_cam_on ? 0x20043 : 0x20001;""")
sub("""		fb->fCtl0[0x18 / 4] = 0x20001;""", """		fb->fCtl0[0x18 / 4] = lv_flush_bits;    /* (mk_fbyuv.py) */
		lv_flush_bits = lv_cam_on ? 0x20043 : 0x20001;""")

# directEligible: the camera pair too
sub("""	return fCtl0 != NULL && layer >= 0 && held[layer] != NULL && held[layer]->gpuPool && !fPowerOff && !fConsShown;""",
    """	if (layer == -2 && lv_hwcam_enabled() && sweet_fb_fit_on()) {     /* (mk_fbyuv.py) a camera layer under a 32-bit one */
		int cam = -1, ui = -1, n = 0;
		for (uint32_t i = 0; i < 4 && i < SWEET_FB_LAYERS; i++) {
			if (!(mask & (1u << i)) || held[i] == NULL) {
				continue;
			}
			n++;
			if (lv_cam_surface(held[i])) {
				cam = (int)i;
			} else if (held[i]->gpuPool && held[i]->bytesPerElement == 4) {
				ui = (int)i;
			}
		}
		return fCtl0 != NULL && n == 2 && cam >= 0 && ui >= 0 && !fPowerOff && !fConsShown;
	}
	return fCtl0 != NULL && layer >= 0 && held[layer] != NULL && held[layer]->gpuPool && !fPowerOff && !fConsShown;""")

# directPresent: the pair -> VIG1 for the camera, the UI layer as the one direct layer
sub("""	if (n != 1) {
		return false;
	}
	SweetSurface *s = sweet_surface_copy(get32(rec, 0x54 + 4 * layer));""", """	if (n == 2 && lv_hwcam_enabled() && sweet_fb_fit_on()) {         /* (mk_fbyuv.py) */
		uint32_t cam = 32, ui = 32;
		for (uint32_t i = 0; i < SWEET_FB_LAYERS; i++) {
			uint32_t id = (mask & (1u << i)) ? get32(rec, 0x54 + 4 * i) : 0;
			SweetSurface *t = id != 0 ? sweet_surface_copy(id) : NULL;
			if (t == NULL) {
				continue;
			}
			if (lv_cam_surface(t)) {
				cam = i;
			} else if (t->gpuPool && t->bytesPerElement == 4) {
				ui = i;
			}
			t->release();
		}
		SweetSurface *cs = cam < 32 && ui < 32 ? sweet_surface_copy(get32(rec, 0x54 + 4 * cam)) : NULL;
		if (cs == NULL) {
			return false;
		}
		(void)topaz_surface_drawn(cs, 100);
		bool ok = lv_cam_program(fCtl0, cs, rec + 0x64 + 16 * cam, rec + 0xc4 + 16 * cam, fWidth, fHeight, fLogicalW, fLogicalH);
		cs->release();
		if (!ok) {
			static uint32_t told;
			if (told++ < 3) {
				IOLog("SWEET FB: the camera layer could not go to the MDP: the CPU composes it\\n");
			}
			return false;
		}
		lv_cam_want = true;
		layer = ui;
		n = 1;
	}
	if (n != 1) {
		return false;
	}
	SweetSurface *s = sweet_surface_copy(get32(rec, 0x54 + 4 * layer));""")
sub("""	s->release();
	return ok;
}

/*
 * lavender (mk_dispdiag.py)""", """	s->release();
	if (!ok) {
		lv_cam_want = false;            /* (mk_fbyuv.py: the copy path shows this frame) */
	}
	return ok;
}

/*
 * lavender (mk_dispdiag.py)""")

# ---------------------------------------------------------------- SweetSurface.cpp: the camera's 4:2:0 frames from the pool
path3 = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
u = open(path3, newline='').read()
old = """	if (!(gpu && s->bytesPerElement == 4 && s->planeCount <= 1 && s->elementWidth == 1 && s->elementHeight == 1 &&
	    s->width >= 1000 && s->height >= 2000 && s->allocSize <= (48u << 20))) {
		return false;
	}"""
assert u.count(old) == 1
u = u.replace(old, """	/*
	 * lavender (mk_fbyuv.py): mediaserverd's two-plane 4:2:0 frames of a camera preview size (the rotated preview the
	 * display shows) come from the pool too: contiguous, the MDP's VIG1 scans them (lv_cam_pool=0: no).
	 */
	static int camPool = -1;
	if (camPool < 0) {
		camPool = 1;
		PE_parse_boot_argn("lv_cam_pool", &camPool, sizeof(camPool));
	}
	if (gpu && camPool && (s->pixelFormat == 0x34323066u || s->pixelFormat == 0x34323076u) && s->planeCount == 2 &&
	    s->width >= 1000 && s->height >= 1000 && s->allocSize <= (16u << 20)) {
		char who[32];
		proc_selfname(who, sizeof(who));
		if (strcmp(who, "mediaserverd") == 0) {
			static uint32_t told;
			if (told++ < 4) {
				IOLog("SWEET SURF: mediaserverd's 4:2:0 %ux%u frame from the GPU pool (for the display)\\n", s->width, s->height);
			}
			return true;
		}
	}
	if (!(gpu && s->bytesPerElement == 4 && s->planeCount <= 1 && s->elementWidth == 1 && s->elementHeight == 1 &&
	    s->width >= 1000 && s->height >= 2000 && s->allocSize <= (48u << 20))) {
		return false;
	}""")
open(path3, 'w', newline='').write(u)

# lv:shot: with the camera on the MDP, the screenshot is the two layers composed by the CPU (the MDP's own mix is not in RAM)
sub("""void
AppleCLCD::swap(const uint8_t *rec)
{
	/*
	 * lavender (mk_fbyuv.py): the +0x104""", """static uint8_t lv_cam_rec[SWEET_FB_SWAP_REC_SIZE];     /* the swap record of the last camera frame */
static uint32_t lv_cam_idx, lv_ui_idx;
static uint64_t lv_shot_pa;                     /* a pool buffer for it, kept */
extern "C" uint64_t topaz_gpu_pool_alloc(uint64_t size, void **va);

extern "C" uint64_t sweet_fb_shot_compose(uint32_t *w, uint32_t *h, uint32_t *stride);
uint64_t
sweet_fb_shot_compose(uint32_t *w, uint32_t *h, uint32_t *stride)
{
	AppleCLCD *fb = sweet_cons_fb;
	if (!lv_cam_on || fb == NULL || !sweet_fb_fit_on()) {
		return 0;
	}
	vm_size_t sz = (vm_size_t)fb->fRowBytes * fb->fHeight;
	if (lv_shot_pa == 0) {
		void *va = NULL;
		lv_shot_pa = topaz_gpu_pool_alloc(sz, &va);
	}
	uint8_t *dst = lv_shot_pa != 0 ? (uint8_t *)topaz_gpu_pool_cached(lv_shot_pa) : NULL;
	if (dst == NULL) {
		IOLog("SWEET FB: no buffer to compose the screenshot in\\n");
		return 0;
	}
	bzero(dst, sz);
	for (int pass = 0; pass < 2; pass++) {
		uint32_t i = pass == 0 ? lv_cam_idx : lv_ui_idx;
		SweetSurface *s = i < SWEET_FB_LAYERS ? sweet_surface_copy(get32(lv_cam_rec, 0x54 + 4 * i)) : NULL;
		if (s == NULL) {
			continue;
		}
		uint8_t *c = s->gpuPool && s->scanoutPhys != 0 ? (uint8_t *)topaz_gpu_pool_cached(s->scanoutPhys) : NULL;
		uint64_t len = s->memory != NULL ? s->memory->getLength() : 0;
		const uint8_t *a = lv_cam_rec + 0x64 + 16 * i, *b = lv_cam_rec + 0xc4 + 16 * i;
		if (c != NULL && len > s->offset && len < (1ull << 31)) {
			sweet_dcache_flush((vm_offset_t)c, (unsigned)len);
			if (pass == 0) {
				const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
				sweet_fit_yuv(dst, fb->fRowBytes, fb->fWidth, fb->fHeight, fb->fLogicalW, fb->fLogicalH, c + yp->offset,
				    yp->bytesPerRow, c + cp->offset, cp->bytesPerRow, yp->width, yp->height, s->pixelFormat == 0x34323066u,
				    (int32_t)get32(a, 0), (int32_t)get32(a, 4), (int32_t)get32(a, 8), (int32_t)get32(a, 12),
				    (int32_t)get32(b, 0), (int32_t)get32(b, 4), (int32_t)get32(b, 8), (int32_t)get32(b, 12));
			} else {
				sweet_fit_copy(dst, fb->fRowBytes, fb->fWidth, fb->fHeight, fb->fLogicalW, fb->fLogicalH, c + s->offset,
				    s->bytesPerRow, len - s->offset, s->width, s->height, (int32_t)get32(a, 0), (int32_t)get32(a, 4),
				    (int32_t)get32(b, 0), (int32_t)get32(b, 4), (int32_t)get32(b, 8), (int32_t)get32(b, 12), true);
			}
		}
		s->release();
	}
	sweet_dcache_flush((vm_offset_t)dst, (unsigned)sz);
	*w = fb->fWidth;
	*h = fb->fHeight;
	*stride = fb->fRowBytes;
	return lv_shot_pa;
}

void
AppleCLCD::swap(const uint8_t *rec)
{
	/*
	 * lavender (mk_fbyuv.py): the +0x104""")
sub("""		lv_cam_want = true;
		layer = ui;
		n = 1;""", """		lv_cam_want = true;
		memcpy(lv_cam_rec, rec, sizeof(lv_cam_rec));
		lv_cam_idx = cam;
		lv_ui_idx = ui;
		layer = ui;
		n = 1;""")

path4 = f'{tree}/bsd/dev/sweet_usb.c'
v = open(path4, newline='').read()
old = """		uint32_t src = ud_vig0 != NULL ? ud_vig0[0x14 / 4] : 0, vsz = ud_vig0 != NULL ? ud_vig0[0x00 / 4] : 0;
		if (src != 0 && src != (uint32_t)reg[0] && (vsz & 0xffff) != 0 && (vsz >> 16) != 0) {"""
assert v.count(old) == 1
v = v.replace(old, """		uint32_t src = ud_vig0 != NULL ? ud_vig0[0x14 / 4] : 0, vsz = ud_vig0 != NULL ? ud_vig0[0x00 / 4] : 0;
		/* lavender (mk_fbyuv.py): the camera on VIG1 under VIG0: the two composed by the CPU for the screenshot */
		uint32_t cw = 0, ch = 0, cs = 0;
		uint64_t cpa = sweet_fb_shot_compose(&cw, &ch, &cs);
		if (cpa != 0) {
			ud.shot_pa = cpa;
			sw = cw;
			sh = ch;
			ss = cs;
		} else if (src != 0 && src != (uint32_t)reg[0] && (vsz & 0xffff) != 0 && (vsz >> 16) != 0) {""")
old = """extern int sweet_fb_wled_diag(int raw);"""
assert v.count(old) == 1
v = v.replace(old, """extern uint64_t sweet_fb_shot_compose(uint32_t *w, uint32_t *h, uint32_t *stride);       /* (mk_fbyuv.py) */
extern int sweet_fb_wled_diag(int raw);""")
open(path4, 'w', newline='').write(v)

open(path, 'w', newline='').write(s)
print('mk_fbyuv: ok')
