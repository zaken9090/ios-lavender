"""lavender: every video under the UI is composed by the display (patch 1492).

The MDP composes a 4:2:0 layer under the UI when its memory is in the GPU pool (mk_fbyuv.py, mk_vidpool.py). Others, videos
below 1000 pixels among them, went to the CPU: 45 ms a frame whatever the video's size. swap() now copies such a frame into
one of five pool pictures (about 1 ms for 1280x720) and shows that one in its place; a swap that does not name the video's
layer keeps the copy. The pictures go back to the pool 5 s after the last one. lv_vid_twin=0: off.

Also: VIG1 is not given a source wider than its 2560 sample line buffer or a reduction of more than 4 (the CPU composes
those); a 4:2:0 surface alone is never scanned as BGRA; and the copy path waits while a screenshot is sent, as the direct
one does (it drew its next frame into the buffer that was being sent: half drawn bars in screenshots, not on the panel).

usage: python mk_vidtwin.py XNU_TREE
"""
import sys

T = sys.argv[1] + '/iokit/Kernel/arm/'


def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:80])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)


edit('LavenderM2Scaler.cpp', [
    ('''/* the next 8-bit picture of the ring for the packed surface p (retained), named as the one shown for p */
''', '''/* (mk_vidtwin.py: was in m2s_twin) an 8-bit 4:2:0 picture in the GPU pool, NULL: no room */
SweetSurface *lv_pool_yuv(uint32_t w, uint32_t h, uint32_t fmt);
SweetSurface *
lv_pool_yuv(uint32_t w, uint32_t h, uint32_t fmt)
{
	uint32_t bpr = (w + 63) & ~63u;
	uint64_t size = ((uint64_t)bpr * h * 3 / 2 + PAGE_MASK) & ~(uint64_t)PAGE_MASK;
	void *va = NULL;
	uint64_t pa = topaz_gpu_pool_alloc(size, &va);
	if (pa == 0) {
		static uint32_t told;
		if (told++ < 4) {
			IOLog("LV M2S: no GPU pool room for a %ux%u picture\\n", w, h);
		}
		return NULL;
	}
	/* (the height of both planes, so the memory covers them; the real height after) */
	SweetSurface *t = sweet_surface_create_physical(pa, w, h * 3 / 2, bpr, fmt);
	if (t == NULL) {
		topaz_gpu_pool_free(pa, size);
		return NULL;
	}
	t->height = h;
	t->bytesPerElement = 1;
	t->planeCount = 2;
	t->planes[0] = (struct sweet_surface_plane){ w, h, bpr, 0, bpr * h, 1, 1, 1 };
	t->planes[1] = (struct sweet_surface_plane){ w / 2, h / 2, bpr, bpr * h, bpr * h / 2, 2, 2, 2 };
	t->gpuPool = true;
	t->scanoutPhys = pa;
	t->poolSize = size;
	return t;
}

/* the next 8-bit picture of the ring for the packed surface p (retained), named as the one shown for p */
'''),
    ('''		uint32_t bpr = (w + 63) & ~63u;
		uint64_t size = ((uint64_t)bpr * h * 3 / 2 + PAGE_MASK) & ~(uint64_t)PAGE_MASK;
		void *va = NULL;
		uint64_t pa = topaz_gpu_pool_alloc(size, &va);
		if (pa == 0) {
			static uint32_t told;
			if (told++ < 4) {
				IOLog("LV M2S: no GPU pool room for a %ux%u picture\\n", w, h);
			}
			return NULL;
		}
		/* (the height of both planes, so the memory covers them; the real height after) */
		t = sweet_surface_create_physical(pa, w, h * 3 / 2, bpr, fmt);
		if (t == NULL) {
			topaz_gpu_pool_free(pa, size);
			return NULL;
		}
		t->height = h;
		t->bytesPerElement = 1;
		t->planeCount = 2;
		t->planes[0] = (struct sweet_surface_plane){ w, h, bpr, 0, bpr * h, 1, 1, 1 };
		t->planes[1] = (struct sweet_surface_plane){ w / 2, h / 2, bpr, bpr * h, bpr * h / 2, 2, 2, 2 };
		t->gpuPool = true;
		t->scanoutPhys = pa;
		t->poolSize = size;
		s_ring[i] = t;
''', '''		t = lv_pool_yuv(w, h, fmt);             /* (mk_vidtwin.py) */
		if (t == NULL) {
			return NULL;
		}
		s_ring[i] = t;
'''),
])
edit('SweetFramebuffer.cpp', [
    ('''	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	int32_t sx = (int32_t)get32(a, 0) & ~1,''', '''	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	/* (mk_vidtwin.py) VIG1's line buffer: 2560 samples; its scaler reduces 4 times at most */
	if (get32(a, 8) > 2560 || (uint64_t)get32(a, 8) * lw > 4ull * get32(b, 8) * pw ||
	    (uint64_t)get32(a, 12) * lh > 4ull * get32(b, 12) * ph) {
		return false;
	}
	int32_t sx = (int32_t)get32(a, 0) & ~1,'''),
    ('''	if (s->scanoutPhys != 0 && s->bytesPerElement == 4 &&
	    s->width >= fWidth && s->height >= fHeight) {''', '''	if (s->scanoutPhys != 0 && s->bytesPerElement == 4 && s->planeCount <= 1 &&     /* (mk_vidtwin.py: no 4:2:0 as BGRA) */
	    s->width >= fWidth && s->height >= fHeight) {'''),
    ('''	lv_fps_copied++;
	IOLockLock(fLock);
	fLastVA = NULL;
''', '''	for (int t = 0; sweet_shot_busy && t < 1500; t++) {     /* (mk_vidtwin.py) a screenshot is being sent from a buffer */
		IOSleep(2);
	}
	lv_fps_copied++;
	IOLockLock(fLock);
	fLastVA = NULL;
'''),
    ('''void
AppleCLCD::swap(const uint8_t *rec)
{
''', '''/*
 * lavender (mk_vidtwin.py): a video layer outside the GPU pool under the UI: its frame copied into a pool picture that the
 * MDP can scan; the swap record with that picture in its place (in out), or rec as it is.
 */
extern SweetSurface *lv_pool_yuv(uint32_t w, uint32_t h, uint32_t fmt);         /* LavenderM2Scaler.cpp */
#define LV_VT_N 5                               /* two queued, one shown, one retired, one to fill */
static IOLock *lv_vt_lock;
static SweetSurface *lv_vt[LV_VT_N];
static uint32_t lv_vt_src, lv_vt_cur;
static thread_call_t lv_vt_tc;

static void
lv_vt_idle(__unused thread_call_param_t p0, __unused thread_call_param_t p1)
{
	IOLockLock(lv_vt_lock);
	for (int i = 0; i < LV_VT_N; i++) {
		OSSafeReleaseNULL(lv_vt[i]);    /* (one on the panel stays until it is replaced: the display holds it) */
	}
	lv_vt_src = 0;
	IOLockUnlock(lv_vt_lock);
}

static const uint8_t *
lv_vid_twin(const uint8_t *rec, uint32_t named, uint8_t *out)
{
	static int on = -1;
	if (on < 0) {
		int v = 1;
		PE_parse_boot_argn("lv_vid_twin", &v, sizeof(v));
		lv_vt_lock = IOLockAlloc();
		lv_vt_tc = thread_call_allocate(lv_vt_idle, NULL);
		on = v != 0 && lv_vt_lock != NULL && lv_vt_tc != NULL;
	}
	if (!on || !lv_hwcam_enabled() || !sweet_fb_fit_on()) {
		return rec;
	}
	const uint32_t mask = get32(rec, 0x104);
	int vid = -1, ui = -1, n = 0;
	for (uint32_t i = 0; i < SWEET_FB_LAYERS; i++) {
		const uint32_t id = (mask & (1u << i)) ? get32(rec, 0x54 + 4 * i) : 0;
		SweetSurface *s = id != 0 ? sweet_surface_copy(id) : NULL;
		if (s == NULL) {
			continue;
		}
		n++;
		if ((s->pixelFormat == 0x34323066u || s->pixelFormat == 0x34323076u) && s->planeCount == 2 && !s->gpuPool) {
			vid = (int)i;
		} else if (s->gpuPool && s->bytesPerElement == 4 && s->planeCount <= 1) {
			ui = (int)i;
		}
		s->release();
	}
	if (n != 2 || vid < 0 || ui < 0) {
		return rec;
	}
	const uint32_t id = get32(rec, 0x54 + 4 * vid);
	SweetSurface *s = sweet_surface_copy(id), *t = NULL;
	if (s == NULL) {
		return rec;
	}
	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	const uint32_t w = yp->width, h = yp->height;
	const uint64_t len = s->memory != NULL ? s->memory->getLength() : 0;
	const uint8_t *va = len != 0 ? (const uint8_t *)s->kernelAddress() : NULL;
	if (va != NULL && ((w | h) & 1) == 0 && w >= 16 && h >= 16 && w <= 2560 && (uint64_t)w * h <= (8u << 20) &&
	    cp->width >= w / 2 && cp->height >= h / 2 && yp->bytesPerRow >= w && cp->bytesPerRow >= w &&
	    (uint64_t)yp->offset + (uint64_t)yp->bytesPerRow * h <= len && (uint64_t)cp->offset + (uint64_t)cp->bytesPerRow * (h / 2) <= len) {
		IOLockLock(lv_vt_lock);
		if ((named & (1u << vid)) == 0 && id == lv_vt_src && lv_vt[lv_vt_cur] != NULL) {
			t = lv_vt[lv_vt_cur];           /* the UI alone changed */
		} else {
			uint32_t c = lv_vt_cur;
			for (int k = 0; k < LV_VT_N; k++) {
				c = (c + 1) % LV_VT_N;
				if (c != lv_vt_cur && (lv_vt[c] == NULL || lv_fb_holds(lv_vt[c]) == 0)) {
					break;
				}
			}
			if (lv_vt[c] != NULL && (lv_vt[c]->width != w || lv_vt[c]->height != h || lv_vt[c]->pixelFormat != s->pixelFormat)) {
				OSSafeReleaseNULL(lv_vt[c]);
			}
			if (lv_vt[c] == NULL) {
				lv_vt[c] = lv_pool_yuv(w, h, s->pixelFormat);
			}
			t = lv_vt[c];
			uint8_t *to = t != NULL ? (uint8_t *)topaz_gpu_pool_cached(t->scanoutPhys) : NULL;
			if (to == NULL) {
				t = NULL;
				lv_vt_src = 0;
			} else {
				const uint64_t t0 = mach_absolute_time();
				(void)topaz_surface_drawn(s, 100);
				for (uint32_t y = 0; y < h; y++) {
					memcpy(to + (uint64_t)y * t->planes[0].bytesPerRow, va + yp->offset + (uint64_t)y * yp->bytesPerRow, w);
				}
				for (uint32_t y = 0; y < h / 2; y++) {
					memcpy(to + t->planes[1].offset + (uint64_t)y * t->planes[1].bytesPerRow,
					    va + cp->offset + (uint64_t)y * cp->bytesPerRow, w);
				}
				sweet_dcache_flush((vm_offset_t)to, (unsigned)(t->planes[1].offset + t->planes[1].size));
				sweet_surface_tags(t, s);
				lv_vt_cur = c;
				lv_vt_src = id;
				static uint32_t said, sw, sh;
				if (said < 12 && (sw != w || sh != h)) {
					uint64_t ns = 0;
					said++;
					sw = w;
					sh = h;
					absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
					IOLog("SWEET FB: the %ux%u video of %s copied for the MDP in %llu us\\n", w, h, s->creator, ns / 1000);
				}
			}
		}
		if (t != NULL) {
			const uint32_t tid = t->id;
			memcpy(out, rec, SWEET_FB_SWAP_REC_SIZE);
			memcpy(out + 0x54 + 4 * vid, &tid, sizeof(tid));
			rec = out;
			uint64_t dl = 0;
			clock_interval_to_deadline(5, kSecondScale, &dl);
			thread_call_enter_delayed(lv_vt_tc, dl);
		}
		IOLockUnlock(lv_vt_lock);
	}
	s->release();
	return rec;
}

void
AppleCLCD::swap(const uint8_t *rec)
{
	const uint32_t lv_named = get32(rec, 0x104);    /* (mk_vidtwin.py) the layers this swap changes */
'''),
    ('''		if (changed) {
			rec = shownRec;
		}
	}
	sweet_fps_count();
''', '''		if (changed) {
			rec = shownRec;
		}
	}
	uint8_t twinRec[SWEET_FB_SWAP_REC_SIZE];
	rec = lv_vid_twin(rec, lv_named, twinRec);      /* (mk_vidtwin.py) */
	sweet_fps_count();
'''),
])
print('mk_vidtwin: ok')
