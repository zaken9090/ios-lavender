"""lavender: the video preview's 8-bit pictures are not rewritten while they are on the panel (patch 1495).

Video and Slo-mo show the preview from M2S's ring of 8-bit pictures (mk_m2sp420.py). It was three, taken in turn with no look at
the display. At 60 frames a second the third one back is 50 ms old, about as long as a frame waits for its swap, is shown and
is let go: no margin. The turn zeroes each cache line before it fills it (dc zva, LavenderTurnNeon.h), so whoever reads a picture
being rewritten finds short black dashes: 16 to 64 pixels in one row, each ending at a 64 byte boundary. They were in 10 of the
220 last screenshots, all of Slo-mo, where putting the picture together takes long enough.

Now the ring has five pictures (made as they are needed, let go 5 s after the last use) and skips those the framebuffer holds or
a screenshot is being made from.

usage: python mk_m2sring.py XNU_TREE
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
    ('static SweetSurface *s_ring[3];\n', '#define M2S_RING 5                      /* (mk_m2sring.py) */\nstatic SweetSurface *s_ring[M2S_RING];\n'),
    ('	for (int i = 0; i < 3; i++) {\n		OSSafeReleaseNULL(s_ring[i]);\n',
     '	for (int i = 0; i < M2S_RING; i++) {\n		OSSafeReleaseNULL(s_ring[i]);\n'),
    ('''	uint32_t i = s_ring_next++ % 3;
''', '''	uint32_t i = s_ring_next++ % M2S_RING;
	for (int n = 1; n < M2S_RING && s_ring[i] != NULL && lv_fb_holds(s_ring[i]) != 0; n++) {      /* (mk_m2sring.py) */
		i = s_ring_next++ % M2S_RING;
	}
'''),
])
edit('SweetFramebuffer.cpp', [
    ('''static uint64_t lv_shot_pa;                     /* a pool buffer for it, kept */
''', '''static uint64_t lv_shot_pa;                     /* a pool buffer for it, kept */
static SweetSurface * volatile lv_shot_src;     /* (mk_m2sring.py) what it is made from now */
'''),
    ('''		const uint8_t *a = lv_cam_rec + 0x64 + 16 * i, *b = lv_cam_rec + 0xc4 + 16 * i;
		if (c != NULL && len > s->offset && len < (1ull << 31)) {
''', '''		const uint8_t *a = lv_cam_rec + 0x64 + 16 * i, *b = lv_cam_rec + 0xc4 + 16 * i;
		lv_shot_src = s;
		if (c != NULL && len > s->offset && len < (1ull << 31)) {
'''),
    ('''				    (int32_t)get32(b, 0), (int32_t)get32(b, 4), (int32_t)get32(b, 8), (int32_t)get32(b, 12), true);
			}
		}
		s->release();
	}
	sweet_dcache_flush((vm_offset_t)dst, (unsigned)sz);
''', '''				    (int32_t)get32(b, 0), (int32_t)get32(b, 4), (int32_t)get32(b, 8), (int32_t)get32(b, 12), true);
			}
		}
		lv_shot_src = NULL;
		s->release();
	}
	sweet_dcache_flush((vm_offset_t)dst, (unsigned)sz);
'''),
    ('''	IOLockUnlock(fb->fLock);
	return r;
}''', '''	IOLockUnlock(fb->fLock);
	return r | (lv_shot_src == s ? 2 : 0);          /* (mk_m2sring.py) */
}'''),
])
print('mk_m2sring: ok')
