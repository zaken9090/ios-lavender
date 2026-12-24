"""lavender: the dark tones' fade (mk_darkfade.py) runs on the conversion's band threads.

In dim light the CPU takes chroma towards grey in the hardware picture before the noise reduction: 3.4 ms a frame at
1920x1080 on the frame tick's thread, a Gold core. Slo-mo's tick then takes 12.9 of its 16.6 ms, and 15.4 once iOS has cut
the Gold cores to 1113 MHz for the heat: every second one to three pictures come too late and are shown twice (the user's
"picture trembles" in Slo-mo on a warm phone in the evening; run q22e68 with lv:tempfake). The four Silver band threads
(mk_ispebands.py) have nothing to do meanwhile: the hardware made the picture.

The fade's row pairs are now shared out as the conversion's rows are, Gold bands 100, Silver ones lv_cam_ewt, through the
band threads' job of mk_vfefetch.py; each band takes its own rows out of the caches and writes them out. Only for the tick's
own call: the panorama pipe and the stills call it from where the band threads may be theirs already.

boot-arg: lv_vfe_fade_par=0: on the tick's thread alone, as before.

usage: python mk_darkfadepar.py XNU_TREE (after mk_afgain.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/iokit/Kernel/arm/LavenderIsp.cpp', [
    # the job's description
    ('''	uint32_t len;                   /* not 0: s[0], so many bytes: out of the caches */
} s_fit;''', '''	uint32_t len;                   /* not 0: s[0], so many bytes: out of the caches */
	uint32_t fade;                  /* (mk_darkfadepar.py) not 0: the dark fade - s[0] luma, d[0] chroma, g: w, h, lo, hi */
} s_fit;'''),
    # row pairs of the fade; the whole of it on the band threads
    ('''static void
isp_darkfade(const uint8_t *y, uint8_t *c, uint32_t w, uint32_t h, bool full)
{''', '''/* lavender (mk_darkfadepar.py): row pairs p0 .. p1 - 1 of the fade, out of the caches before and after */
static void
isp_fade_rows(const uint8_t *y, uint8_t *c, uint32_t w, uint32_t p0, uint32_t p1, uint32_t lo, uint32_t hi)
{
	if (p1 <= p0) {
		return;
	}
	sweet_dcache_flush((vm_offset_t)(y + (uint64_t)2 * p0 * w), 2 * (p1 - p0) * w);
	sweet_dcache_flush((vm_offset_t)(c + (uint64_t)p0 * w), (p1 - p0) * w);
	for (uint32_t p = p0; p < p1; p++) {
		lv_neon_darkfade(y + (uint64_t)2 * p * w, y + (uint64_t)(2 * p + 1) * w, c + (uint64_t)p * w, w, lo, hi);
	}
	sweet_dcache_flush((vm_offset_t)(c + (uint64_t)p0 * w), (p1 - p0) * w);
}

/* (the same, shared out among the band threads; false: not done) */
static bool isp_fade_run(const uint8_t *y, uint8_t *c, uint32_t w, uint32_t h, uint32_t lo, uint32_t hi);

static void
isp_darkfade(const uint8_t *y, uint8_t *c, uint32_t w, uint32_t h, bool full, bool par = false)
{'''),
    ('''	const uint64_t t0 = mach_absolute_time();
	sweet_dcache_flush((vm_offset_t)y, w * h);
	sweet_dcache_flush((vm_offset_t)c, w * h / 2);
	for (uint32_t r = 0; r + 1 < h; r += 2) {
		lv_neon_darkfade(y + (uint64_t)r * w, y + (uint64_t)(r + 1) * w, c + (uint64_t)(r / 2) * w, w, lo, hi);
	}
	sweet_dcache_flush((vm_offset_t)c, w * h / 2);
	took += mach_absolute_time() - t0;''', '''	const uint64_t t0 = mach_absolute_time();
	if (!(par && isp_fade_run(y, c, w, h, lo, hi))) {       /* lavender (mk_darkfadepar.py) */
		isp_fade_rows(y, c, w, 0, h / 2, lo, hi);
	}
	took += mach_absolute_time() - t0;'''),
    # the tick's call: the band threads are idle, the hardware made the picture
    ('''		isp_darkfade(src, (uint8_t *)(uintptr_t)srcc, fw, sh, full);''',
     '''		isp_darkfade(src, (uint8_t *)(uintptr_t)srcc, fw, sh, full, true);'''),
    # a band's share
    ('''	if (s_fit.on && s_fit.len != 0) {       /* (mk_vfefetch.py) */''',
     '''	if (s_fit.on && s_fit.fade != 0) {      /* (mk_darkfadepar.py) row pairs by weight: Gold bands 100, Silver ones s_cam_ewt */
		const uint32_t n = s_job.bands, pairs = s_fit.g[1] / 2;
		uint32_t tw = 0, a0 = 0, a1 = 0;
		for (uint32_t i = 0; i < n; i++) {
			const uint32_t wt = i < s_cam_gold ? 100 : s_cam_ewt;
			tw += wt;
			a0 += i < k ? wt : 0;
			a1 += i <= k ? wt : 0;
		}
		isp_fade_rows(s_fit.s[0], s_fit.d[0], s_fit.g[0], (uint32_t)((uint64_t)pairs * a0 / tw),
		    k + 1 == n ? pairs : (uint32_t)((uint64_t)pairs * a1 / tw), s_fit.g[2], s_fit.g[3]);
		return;
	}
	if (s_fit.on && s_fit.len != 0) {       /* (mk_vfefetch.py) */'''),
    # the job
    ('''static void
isp_flush(const uint8_t *va, uint32_t len)
{''', '''/* lavender (mk_darkfadepar.py): the dark fade as a job of the band threads */
static bool
isp_fade_run(const uint8_t *y, uint8_t *c, uint32_t w, uint32_t h, uint32_t lo, uint32_t hi)
{
	static uint32_t on = ~0u;
	if (on == ~0u) {
		uint32_t v = 1;
		(void)PE_parse_boot_argn("lv_vfe_fade_par", &v, sizeof(v));
		on = v != 0;
	}
	if (on == 0 || s_band_threads == 0 || h < 256) {
		return false;
	}
	s_fit.s[0] = y;
	s_fit.d[0] = c;
	s_fit.g[0] = w;
	s_fit.g[1] = h;
	s_fit.g[2] = lo;
	s_fit.g[3] = hi;
	s_fit.fade = 1;
	const bool ok = isp_fit_run();
	s_fit.fade = 0;
	return ok;
}

static void
isp_flush(const uint8_t *va, uint32_t len)
{'''),
])
print('mk_darkfadepar: ok')
