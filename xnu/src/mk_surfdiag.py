"""lavender DIAG: who makes and who CPU-locks the big two-plane surfaces (the video poster in Photos).

usage: python mk_surfdiag.py XNU_TREE
"""
import sys

t = sys.argv[1]
p = f'{t}/iokit/Kernel/arm/SweetSurface.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''	if (ret != kIOReturnSuccess || sweet_surface_creates_logged < 64) {''',
    '''	static uint32_t lv_sd_creates;          /* lavender DIAG (mk_surfdiag.py) */
	if (ret == kIOReturnSuccess && s->planeCount == 2 && s->width >= 1000 && s->height >= 1000 && lv_sd_creates < 80) {
		lv_sd_creates++;
		uint64_t dpa = s->memory != NULL ? s->memory->getPhysicalSegment(0, NULL, kIOMemoryMapperNone) : 0;
		IOLog("SWEET SURF DIAG: %s create id %u %ux%u fmt 0x%x planes bpr %u/%u off %u/%u h %u/%u alloc %u pool %d arena %d pa %#llx\\n",
		    s->creator, s->id, s->width, s->height, s->pixelFormat, s->planes[0].bytesPerRow, s->planes[1].bytesPerRow,
		    s->planes[0].offset, s->planes[1].offset, s->planes[0].height, s->planes[1].height, s->allocSize, s->gpuPool,
		    s->arenaChunk, dpa);
	}
	if (ret != kIOReturnSuccess || sweet_surface_creates_logged < 64) {''')
sub('''	lv_surface_fresh(s, ((uintptr_t)options & kIOSurfaceLockReadOnly) != 0);       /* lavender: mk_gpuwinval.py */''',
    '''	lv_surface_fresh(s, ((uintptr_t)options & kIOSurfaceLockReadOnly) != 0);       /* lavender: mk_gpuwinval.py */
	{
		static uint32_t lv_sd_locks;            /* lavender DIAG (mk_surfdiag.py) */
		if (s->planeCount == 2 && s->width >= 1000 && s->height >= 1000 && lv_sd_locks < 120) {
			char nm[32];
			proc_selfname(nm, sizeof(nm));
			lv_sd_locks++;
			IOLog("SWEET SURF DIAG: %s locks id %u %ux%u (%s)\\n", nm, s->id, s->width, s->height,
			    ((uintptr_t)options & kIOSurfaceLockReadOnly) ? "read" : "write");
		}
	}''')
open(p, 'w', newline='\n').write(s)
print('mk_surfdiag: ok')

# M2S: an ASCII picture (luma, 36 x 24) of the source and the result of backboardd's rotations
p2 = f'{t}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s2 = open(p2, newline='').read()
old = '''		sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
		t_in = t1 - t0;'''
assert s2.count(old) == 1
s2 = s2.replace(old, '''		sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
		{
			static uint32_t lv_sd_pics;             /* lavender DIAG (mk_surfdiag.py) */
			char nm[32];
			proc_selfname(nm, sizeof(nm));
			if (d.s->planeCount == 2 && d.w >= 1000 && lv_sd_pics < 10 && d.h >= 1000) {
				lv_sd_pics++;
				const struct m2pic *pp[2] = { &s, &d };
				for (int q = 0; q < 2; q++) {
					const struct m2pic *mq = pp[q];
					const struct sweet_surface_plane *yp = &mq->s->planes[0];
					IOLog("SWEET SURF DIAG: m2s by %s %s surface %u %ux%u bpr %u off %u flags %#x\\n", nm, q ? "to" : "from", mq->s->id,
					    mq->w, mq->h, yp->bytesPerRow, yp->offset, tf);
					for (uint32_t rr = 0; rr < 24; rr++) {
						char line[40];
						for (uint32_t c = 0; c < 36; c++) {
							uint32_t yy = rr * mq->h / 24, xx = c * mq->w / 36;
							uint8_t v = mq->va[yp->offset + (uint64_t)yy * yp->bytesPerRow + xx];
							line[c] = " .:-=+*#%@"[v * 10 / 256];
						}
						line[36] = 0;
						IOLog("SWEET SURF DIAG: m2s |%s|\\n", line);
					}
				}
			}
		}
		t_in = t1 - t0;''')
open(p2, 'w', newline='\n').write(s2)
print('mk_surfdiag m2s: ok')

# lv:surfdump S: the newest 1080x1920 two-plane surface Camera made, copied (4 MB at most) into 1 MB chunks;
# lv:surfdump K k: chunk k over USB (tools/steps.py "blob")
s = open(p, newline='').read()
s = s.rstrip('\n') + '''

/* lavender DIAG (mk_surfdiag.py) */
extern "C" void lv_usb_shot_raw(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);
extern "C" void *topaz_gpu_pool_cached(uint64_t pa);
#define LV_SD_CH        (1u << 20)
static uint8_t *lv_sd_va[4];
static uint64_t lv_sd_pa[4];
static uint32_t lv_sd_n, lv_sd_len;

extern "C" void
lv_surf_dump_cmd(const char *arg)
{
	while (*arg == ' ') {
		arg++;
	}
	if (*arg == 'K') {
		uint32_t k = arg[1] == ' ' ? (uint32_t)(arg[2] - '0') : 0;
		uint32_t len = k < lv_sd_n && lv_sd_len > k * LV_SD_CH ? MIN(lv_sd_len - k * LV_SD_CH, LV_SD_CH) : 0;
		printf("LV SURF DUMP: chunk %u: %u bytes\\n", k, len);
		if (len != 0) {
			sweet_dcache_flush((vm_offset_t)lv_sd_va[k], LV_SD_CH);
			lv_usb_shot_raw(lv_sd_pa[k], len, 1, len);
		}
		return;
	}
	for (; lv_sd_n < 4; lv_sd_n++) {
		IOBufferMemoryDescriptor *b = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
		    kIODirectionInOut | kIOMemoryPhysicallyContiguous, LV_SD_CH, 4096);
		if (b == NULL) {
			break;
		}
		lv_sd_va[lv_sd_n] = (uint8_t *)b->getBytesNoCopy();
		lv_sd_pa[lv_sd_n] = b->getPhysicalSegment(0, NULL, kIOMemoryMapperNone);
	}
	if (*arg == 'O') {                      /* O: live GPU pool surfaces whose memory overlaps */
		uint32_t n = 0, bad = 0;
		IOLockLock(sweet_surface_lock);
		for (SweetSurface *a = sweet_surface_all; a != NULL; a = a->allNext) {
			if (!a->gpuPool || a->scanoutPhys == 0) {
				continue;
			}
			n++;
			uint64_t a1 = a->scanoutPhys + (a->poolSize ? a->poolSize : a->allocSize);
			for (SweetSurface *b = a->allNext; b != NULL; b = b->allNext) {
				uint64_t b1 = b->scanoutPhys + (b->poolSize ? b->poolSize : b->allocSize);
				if (b->gpuPool && b->scanoutPhys != 0 && b->scanoutPhys < a1 && a->scanoutPhys < b1 && bad++ < 20) {
					printf("LV SURF DUMP: overlap: %u %ux%u 0x%x by %s %#llx+%#llx and %u %ux%u 0x%x by %s %#llx+%#llx\\n",
					    a->id, a->width, a->height, a->pixelFormat, a->creator, a->scanoutPhys, a1 - a->scanoutPhys,
					    b->id, b->width, b->height, b->pixelFormat, b->creator, b->scanoutPhys, b1 - b->scanoutPhys);
				}
			}
		}
		IOLockUnlock(sweet_surface_lock);
		printf("LV SURF DUMP: %u pool surfaces, %u overlaps\\n", n, bad);
		return;
	}
	SweetSurface *s = NULL;
	uint32_t skip = (arg[0] == 'S' || arg[0] == 'V' || arg[0] == 'B') && arg[1] == ' ' ? (uint32_t)(arg[2] - '0') : 0;
	bool vid = arg[0] == 'V', ui = arg[0] == 'U';  /* U: backboardd's newest screen-sized BGRA (the UI layer), from row 200 */               /* V: mediaserverd's 1920x1080 frames (the video layer's) */
	const char *who = arg[0] == 'B' ? "backboardd" : "Camera";     /* B: backboardd's rotated ones (the display layer) */
	IOLockLock(sweet_surface_lock);
	for (SweetSurface *t = sweet_surface_all; t != NULL; t = t->allNext) {
		bool want = vid ? t->width == 1920 && t->height == 1080 && strcmp(t->creator, "mediaserverd") == 0 :
		    t->width == 1080 && t->height == 1920 && strcmp(t->creator, who) == 0;
		if (ui) {
			want = t->width >= 1000 && t->height >= 2000 && t->bytesPerElement == 4 && strcmp(t->creator, "backboardd") == 0;
		}
		if (want && (ui || t->planeCount == 2) && skip-- == 0) {
			s = t;
			s->retain();
			break;
		}
	}
	IOLockUnlock(sweet_surface_lock);
	if (s == NULL) {
		printf("LV SURF DUMP: no surface\\n");
		return;
	}
	uint8_t *va = (uint8_t *)s->kernelAddress();
	uint32_t from = ui ? 200 * s->bytesPerRow : 0;
	uint32_t len = MIN(s->allocSize - MIN(from, s->allocSize), lv_sd_n * LV_SD_CH);
	if (ui && s->gpuPool && s->scanoutPhys != 0) {
		uint8_t *cv = (uint8_t *)topaz_gpu_pool_cached(s->scanoutPhys);
		va = cv != NULL ? cv : va;
	}
	if (va != NULL) {
		sweet_dcache_flush((vm_offset_t)va, s->allocSize);
		va += from;
		for (uint32_t o = 0; o < len; o += LV_SD_CH) {
			memcpy(lv_sd_va[o / LV_SD_CH], va + o, MIN(LV_SD_CH, len - o));
		}
		lv_sd_len = len;
	}
	printf("LV SURF DUMP: surface %u %ux%u fmt 0x%x bpr %u pool %d pa %#llx by %s: planes bpr %u/%u off %u/%u alloc %u, %u bytes kept\\n", s->id,
	    s->width, s->height, s->pixelFormat, s->bytesPerRow, s->gpuPool, s->scanoutPhys, s->creator, s->planes[0].bytesPerRow, s->planes[1].bytesPerRow,
	    s->planes[0].offset, s->planes[1].offset, s->allocSize, va != NULL ? len : 0);
	s->release();
}
'''
open(p, 'w', newline='\n').write(s)

p3 = f'{t}/bsd/dev/sweet_usb.c'
s3 = open(p3, newline='').read()
old = '''	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {'''
assert s3.count(old) == 1
s3 = s3.replace(old, '''	} else if (strncmp(cmd, "lv:surfdump", 11) == 0) {
		extern void lv_surf_dump_cmd(const char *arg);  /* lavender DIAG (mk_surfdiag.py) */
		lv_surf_dump_cmd(cmd + 11);
''' + old)
open(p3, 'w', newline='\n').write(s3)
print('mk_surfdiag dump: ok')

# frees of the big two-plane surfaces
s = open(p, newline='').read()
old = '''void
SweetSurface::free()
{
'''
assert s.count(old) == 1
s = s.replace(old, old + '''	{
		static uint32_t lv_sd_frees;            /* lavender DIAG (mk_surfdiag.py) */
		if (planeCount == 2 && width >= 1000 && height >= 1000 && lv_sd_frees < 200) {
			lv_sd_frees++;
			IOLog("SWEET SURF DIAG: free id %u %ux%u by %s\\n", id, width, height, creator);
		}
	}
''')
open(p, 'w', newline='\n').write(s)
print('mk_surfdiag free: ok')

# the display's 4:2:0 layers: which surface, which rectangles
p4 = f'{t}/iokit/Kernel/arm/SweetFramebuffer.cpp'
s4 = open(p4, newline='').read()
old = '''			(void)topaz_surface_drawn(s, 100);
			sweet_fit_yuv(dst, fRowBytes, fWidth, fHeight, fLogicalW, fLogicalH, (const uint8_t *)(base + yp->offset),'''
assert s4.count(old) == 1
s4 = s4.replace(old, '''			(void)topaz_surface_drawn(s, 100);
			{
				static uint32_t lv_sd_layers, lv_sd_last;      /* lavender DIAG (mk_surfdiag.py) */
				if (s->id != lv_sd_last && lv_sd_layers < 40) {
					lv_sd_layers++;
					lv_sd_last = s->id;
					IOLog("SWEET SURF DIAG: fb layer %u: surface %u %ux%u fmt 0x%x by %s bpr %u/%u off %u/%u h %u/%u pool %d "
					    "a %d,%d %dx%d b %d,%d %dx%d\\n", layer, s->id, s->width, s->height, s->pixelFormat, s->creator,
					    yp->bytesPerRow, cp->bytesPerRow, yp->offset, cp->offset, yp->height, cp->height, s->gpuPool,
					    (int32_t)get32(a, 0), (int32_t)get32(a, 4), (int32_t)get32(a, 8), (int32_t)get32(a, 12),
					    (int32_t)get32(b, 0), (int32_t)get32(b, 4), (int32_t)get32(b, 8), (int32_t)get32(b, 12));
				}
			}
			sweet_fit_yuv(dst, fRowBytes, fWidth, fHeight, fLogicalW, fLogicalH, (const uint8_t *)(base + yp->offset),''')
open(p4, 'w', newline='\n').write(s4)
print('mk_surfdiag fb: ok')

# every layer of a fit swap
s4 = open(p4, newline='').read()
old = '''		SweetSurface *s = sweet_surface_copy(id);
		if (s == NULL) {
			continue;
		}
		bool full = s->pixelFormat == 0x34323066u, video = s->pixelFormat == 0x34323076u;        /* '420f', '420v' */'''
assert s4.count(old) == 1
s4 = s4.replace(old, '''		SweetSurface *s = sweet_surface_copy(id);
		if (s == NULL) {
			continue;
		}
		{
			static uint32_t lv_sd_all, lv_sd_seen[8];     /* lavender DIAG (mk_surfdiag.py) */
			if (layer < 8 && lv_sd_seen[layer] != id && lv_sd_all < 60) {
				const uint8_t *qa = rec + 0x64 + 16 * layer, *qb = rec + 0xc4 + 16 * layer;
				lv_sd_all++;
				lv_sd_seen[layer] = id;
				IOLog("SWEET SURF DIAG: fb any layer %u of mask %#x: surface %u %ux%u fmt 0x%x by %s bpr %u alloc %u pool %d "
				    "a %d,%d %dx%d b %d,%d %dx%d\\n", layer, mask, s->id, s->width, s->height, s->pixelFormat, s->creator,
				    s->bytesPerRow, s->allocSize, s->gpuPool, (int32_t)get32(qa, 0), (int32_t)get32(qa, 4),
				    (int32_t)get32(qa, 8), (int32_t)get32(qa, 12), (int32_t)get32(qb, 0), (int32_t)get32(qb, 4),
				    (int32_t)get32(qb, 8), (int32_t)get32(qb, 12));
			}
		}
		bool full = s->pixelFormat == 0x34323066u, video = s->pixelFormat == 0x34323076u;        /* '420f', '420v' */''')
open(p4, 'w', newline='\n').write(s4)
print('mk_surfdiag fb all: ok')
