"""lavender: a video alone on the screen is shown by the display, and scaled pictures say what they hold (patch 1492).

Once the player's buttons fade, iOS gives the display one layer, the 4:2:0 video. The MDP composed such a layer only under a UI
layer, so the CPU drew these frames: 16-27 ms each, a 720p60 video at 20 frames a second, and nothing drew the rest of
the screen: the bars beside the picture showed the video before it or the boot console (run vs1217a). lv_cam_program
now takes the layer alone as well: VIG1 in VIG0's place over the mixer's border colour, black. The copy path, where it
is still needed, clears its buffer first when no layer covers the screen.

A video of up to 720p goes to the display as the decoder wrote it, not scaled: mediaserverd's '420v' surfaces come from the GPU
pool from 240 lines on (it was 1000), contiguous, so that the MDP can scan them.

backboardd has the M2 scaler make a full range picture of every video frame under a UI. The scaler moves or filters samples and does
not convert colours, but CoreAnimation tags the picture as if it had (P3, no matrix): BT.709 videos had reds and greens too
strong (200,30,30 as 224,5,28). The scaler now writes the source's tags into its 4:2:0 destination. Such a picture of the
same size, not turned, takes the row copy with the NEON range conversion (mk_m2sfull.py) instead of the filter: 10 -> 4 ms.

Also: VIG1 is not given a source wider than its 2560 sample line buffer or a reduction of more than 4 (the CPU composes
those); a 4:2:0 surface alone is never scanned as BGRA; and the copy path waits while a screenshot is sent, as the direct
one does (it drew its next frame into the buffer that was being sent: half drawn bars in screenshots, not on the panel).

usage: python mk_vidsolo.py XNU_TREE
"""
import sys

T = sys.argv[1] + '/iokit/Kernel/arm/'


def edit(p, pairs):
    s = open(T + p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, s.count(a), a[:80])
        s = s.replace(a, b)
    open(T + p, 'w', newline='').write(s)


edit('SweetSurface.h', [('''void sweet_surface_tags(SweetSurface *to, SweetSurface *from);
''', '''void sweet_surface_tags(SweetSurface *to, SweetSurface *from);
/* lavender (mk_vidsolo.py): to holds from's samples, not converted: from's colour tags, if it has any */
void sweet_surface_label(SweetSurface *to, SweetSurface *from);
''')])
edit('SweetSurface.cpp', [('''void
sweet_surface_tags(SweetSurface *to, SweetSurface *from)
''', '''static void sweet_values_changed(SweetSurface *s);

void
sweet_surface_label(SweetSurface *to, SweetSurface *from)
{
	if (to->state == NULL || from->state == NULL) {
		return;
	}
	const uint8_t *a = (const uint8_t *)from->state->getBytesNoCopy() + SWEET_SURFACE_STATE_BULK + 0x3a;
	uint8_t *b = (uint8_t *)to->state->getBytesNoCopy() + SWEET_SURFACE_STATE_BULK + 0x3a;
	if ((a[0] | a[1] | a[2]) == 0) {
		return;
	}
	const uint8_t t[3] = { (uint8_t)((sweet_surface_colour(from) & 1) ? 1 : 6), a[1], a[2] };
	if (memcmp(b, t, sizeof(t)) != 0) {
		IOLockLock(sweet_surface_lock);
		memcpy(b, t, sizeof(t));
		*(uint32_t *)(void *)((uint8_t *)to->state->getBytesNoCopy() + SWEET_SURFACE_STATE_YCBCR) = t[0];
		sweet_values_changed(to);
		IOLockUnlock(sweet_surface_lock);
	}
}

void
sweet_surface_tags(SweetSurface *to, SweetSurface *from)
''')])
edit('SweetSurface.cpp', [('''	if (gpu && camPool && (s->pixelFormat == 0x34323066u || s->pixelFormat == 0x34323076u) && s->planeCount == 2 &&
	    s->width >= 1000 && s->height >= 1000 && s->allocSize <= (16u << 20)) {
''', '''	const uint32_t camMin = s->pixelFormat == 0x34323076u ? 240 : 1000;     /* (mk_vidsolo.py) '420v': decoded video */
	if (gpu && camPool && (s->pixelFormat == 0x34323066u || s->pixelFormat == 0x34323076u) && s->planeCount == 2 &&
	    s->width >= camMin && s->height >= camMin && s->allocSize <= (16u << 20)) {
''')])
edit('LavenderM2Scaler.cpp', [
    ('''(d.full && s_m2s_neon != 0 && (rot & 1) != 0)) &&      /* (mk_m2sfull.py) */
''', '''(d.full && s_m2s_neon != 0 && ((rot & 1) != 0 || tf == 0))) &&      /* (mk_m2sfull.py, mk_vidsolo.py) */
'''),
    ('''		for (uint32_t tj = 0; tj < h; tj += 32) {
			for (uint32_t ti = 0; ti < w; ti += 32) {
				for (uint32_t j = tj; j < h && j < tj + 32; j++) {
					uint8_t *row = dst + (uint64_t)j * dbpr;
''', '''		if (tf == 0) {                                  /* (mk_vidsolo.py) not turned: whole rows */
			const uint32_t n = pl ? 2 * w : w;
			for (uint32_t j = 0; j < h; j++) {
				memcpy(dst + (uint64_t)j * dbpr, src + (uint64_t)j * sbpr, n);
				if (d->full && !s->full) {
					lv_neon_full(dst + (uint64_t)j * dbpr, dbpr, n, 1, pl != 0);
				}
			}
			continue;
		}
		for (uint32_t tj = 0; tj < h; tj += 32) {
			for (uint32_t ti = 0; ti < w; ti += 32) {
				for (uint32_t j = tj; j < h && j < tj + 32; j++) {
					uint8_t *row = dst + (uint64_t)j * dbpr;
'''),
    ('''		sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
		t_in = t1 - t0;
''', '''		sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
		if (pk == NULL && s.kind != M2_BGRA && d.kind != M2_BGRA) {
			sweet_surface_label(d.s, s.s);  /* (mk_vidsolo.py) */
		}
		t_in = t1 - t0;
'''),
])
edit('SweetFramebuffer.cpp', [
    ('''lv_cam_program(volatile uint32_t *ctl0, SweetSurface *s, const uint8_t *a, const uint8_t *b, uint32_t pw, uint32_t ph,
    uint32_t lw, uint32_t lh)
{
''', '''lv_cam_program(volatile uint32_t *ctl0, SweetSurface *s, const uint8_t *a, const uint8_t *b, uint32_t pw, uint32_t ph,
    uint32_t lw, uint32_t lh, bool solo)
{
'''),
    ('''	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	int32_t sx = (int32_t)get32(a, 0) & ~1,''', '''	const struct sweet_surface_plane *yp = &s->planes[0], *cp = &s->planes[1];
	/* (mk_vidsolo.py) VIG1's line buffer: 2560 samples; its scaler reduces 4 times at most */
	if (get32(a, 8) > 2560 || (uint64_t)get32(a, 8) * lw > 4ull * get32(b, 8) * pw ||
	    (uint64_t)get32(a, 12) * lh > 4ull * get32(b, 12) * ph) {
		return false;
	}
	int32_t sx = (int32_t)get32(a, 0) & ~1,'''),
    ('''	uint32_t st = lv_layer0_saved & 7;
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
''', '''	uint32_t st = lv_layer0_saved & 7;
	lm[lv_blend_off / 4 + 1] = 0xff;
	lm[lv_blend_off / 4 + 2] = 0;
	if (solo) {                             /* (mk_vidsolo.py) VIG1 in VIG0's stage, opaque, over the border: black */
		lm[lv_blend_off / 4] = 1u << 8;                                 /* fg const 0xff, bg const 0 */
		lm[0] = lv_lmop_saved;
		lm[0x08 / 4] = 0;
		lm[0x10 / 4] = 0;
		ctl0[0] = (lv_layer0_saved & ~((7u << 3) | 7u)) | (1u << 24) | (st << 3);
	} else {
		lm[lv_blend_off / 4] = (2u << 8) | (1u << 10);                  /* fg const 0xff, bg = 1 - fg pixel alpha */
		lm[0] = lv_lmop_saved | (1u << (st - 2 + 1));                   /* keep the fg alpha of that stage */
		ctl0[0] = (lv_layer0_saved & ~((1u << 24) | (7u << 3))) | (1u << 3);    /* VIG1 at the base, no border */
	}
	__asm__ volatile("dsb sy" ::: "memory");
	static int was_solo = -1;
	if (!lv_cam_on || was_solo != (int)solo) {
		IOLog("SWEET FB: the MDP composes the camera layer%s: VIG1 %ux%u at %u,%u of %ux%u -> %lldx%lld at %lld,%lld (%s range)\\n",
		    solo ? ", alone" : "", sw, sh, sx, sy, yp->width, yp->height, ow, oh, ox, oy, full ? "full" : "video");
	}
	was_solo = solo;
	lv_cam_on = true;
'''),
    ('''	if (n == 2 && lv_hwcam_enabled() && sweet_fb_fit_on()) {         /* (mk_fbyuv.py) */
''', '''	if (n == 1 && lv_hwcam_enabled() && sweet_fb_fit_on() && fScanPhys != 0) {      /* (mk_vidsolo.py) a video alone */
		SweetSurface *v = sweet_surface_copy(get32(rec, 0x54 + 4 * layer));
		if (v != NULL && lv_cam_surface(v)) {
			(void)topaz_surface_drawn(v, 100);
			const bool shown = lv_cam_program(fCtl0, v, rec + 0x64 + 16 * layer, rec + 0xc4 + 16 * layer, fWidth, fHeight,
			    fLogicalW, fLogicalH, true);
			v->release();
			if (shown) {
				lv_cam_want = true;
				memcpy(lv_cam_rec, rec, sizeof(lv_cam_rec));
				lv_cam_idx = layer;
				lv_ui_idx = SWEET_FB_LAYERS;    /* none */
				fScaleWant = fScaleOn;
				scanFrom(fScanPhys, fScanStride);       /* VIG0 is not staged: as it was */
				lv_fps_direct++;
			}
			return shown;
		}
		OSSafeReleaseNULL(v);
	}
	if (n == 2 && lv_hwcam_enabled() && sweet_fb_fit_on()) {         /* (mk_fbyuv.py) */
'''),
    ('''rec + 0x64 + 16 * cam, rec + 0xc4 + 16 * cam, fWidth, fHeight, fLogicalW, fLogicalH);
''', '''rec + 0x64 + 16 * cam, rec + 0xc4 + 16 * cam, fWidth, fHeight, fLogicalW, fLogicalH,
		    false);
'''),
    ('''	if (s->scanoutPhys != 0 && s->bytesPerElement == 4 &&
	    s->width >= fWidth && s->height >= fHeight) {''', '''	if (s->scanoutPhys != 0 && s->bytesPerElement == 4 && s->planeCount <= 1 &&     /* (mk_vidsolo.py: no 4:2:0 as BGRA) */
	    s->width >= fWidth && s->height >= fHeight) {'''),
    ('''	lv_fps_copied++;
	IOLockLock(fLock);
	fLastVA = NULL;
''', '''	for (int t = 0; sweet_shot_busy && t < 1500; t++) {     /* (mk_vidsolo.py) a screenshot is being sent from a buffer */
		IOSleep(2);
	}
	lv_fps_copied++;
	IOLockLock(fLock);
	fLastVA = NULL;
'''),
    ('''	/* lavender (mk_fbyuv.py): two-plane 4:2:0 layers (the camera preview) under the others */
	bool yuv_under = false;
''', '''	{                                       /* lavender (mk_vidsolo.py): no layer covers the screen: black behind them */
		bool covered = false;
		for (uint32_t i = 0; i < SWEET_FB_LAYERS; i++) {
			const uint8_t *b = rec + 0xc4 + 16 * i;
			covered = covered || ((mask & (1u << i)) && get32(rec, 0x54 + 4 * i) != 0 && (int32_t)get32(b, 0) <= 0 &&
			    (int32_t)get32(b, 4) <= 0 && (int64_t)(int32_t)get32(b, 0) + get32(b, 8) >= fLogicalW &&
			    (int64_t)(int32_t)get32(b, 4) + get32(b, 12) >= fLogicalH);
		}
		for (uint32_t y = 0; !covered && y < fHeight; y++) {
			/* (plain stores: without back buffers dst is the panel memory) */
			volatile uint32_t *row = (volatile uint32_t *)(void *)(dst + (uint64_t)y * fRowBytes);
			for (uint32_t x = 0; x < fWidth; x++) {
				row[x] = 0xff000000u;
			}
		}
	}
	/* lavender (mk_fbyuv.py): two-plane 4:2:0 layers (the camera preview) under the others */
	bool yuv_under = false;
'''),
])
print('mk_vidsolo: ok')
