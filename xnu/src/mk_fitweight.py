"""lavender: an enlargement's rows are shared out among the band threads by weight (xnu 1611).

Panorama's preview lost 16-20 of 300 frames in dim light (the user's "preview tears a little in a dark room", manual
run man1224b; the bench runs, lens down on the desk, have the same): the frame tick took 33.9-34.7 ms of its 33.3. The
tick waits for the pipeline's step B, the CPP's noise reduction (12.9 ms) and then the enlargement to 4032x3024
(15-17 ms). The enlargement's rows went to the band threads in equal parts (mk_vfefetch.py): the caller's part on a
Gold core and four parts on the Silver band threads (the default layout since mk_ispgoldsilver.py), so the Gold part
was done early and the whole took as long as a Silver fifth. In dim light the preview's dark fade (mk_darkfadepar.py)
is one more job for the same band threads, one job at a time, and that is what pushed B over the frame.

Now the rows are shared out as the conversion's and the fade's are: a Gold band 100, a Silver one lv_fit_ewt. The
other callers of the enlargement (the telephoto's picture, stills) get the same split.

boot-arg: lv_fit_ewt=N (default below), 0: equal parts, as before.
Line: "LV ISP: pano pipe: enlargement by band ... us" every 60 frames beside the pipe's other lines.

usage: python mk_fitweight.py XNU_TREE (after mk_haltrestart.py)
"""
import sys

EWT = 37


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/iokit/Kernel/arm/LavenderNeon.cpp', [
    ('''bool
lv_neon_fit_part(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8], uint32_t k0, uint32_t n)
{
	static struct scn_h8 t[2][FIT_W / 8];''', '''bool lv_neon_fit_span(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8], uint32_t k0,
    uint32_t a0, uint32_t a1, uint32_t n);
bool
lv_neon_fit_part(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8], uint32_t k0, uint32_t n)
{
	return lv_neon_fit_span(sy, sc, dy, dc, g, k0, k0, k0 + 1, n);
}

/* lavender (mk_fitweight.py): rows a0 / n .. a1 / n of the picture, with the row buffers of thread k0; n 0: the tables */
bool
lv_neon_fit_span(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8], uint32_t k0,
    uint32_t a0, uint32_t a1, uint32_t n)
{
	static struct scn_h8 t[2][FIT_W / 8];'''),
    ('''		const uint32_t v0 = rows * k0 / n, v1 = rows * (k0 + 1) / n;
''', '''		const uint32_t v0 = (uint32_t)((uint64_t)rows * a0 / n), v1 = (uint32_t)((uint64_t)rows * a1 / n);
'''),
])

edit('/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''static uint32_t s_band_us[ISP_NBAND];           /* lavender (mk_ispwait.py): each band's time in the last frame */
''', '''static uint32_t s_band_us[ISP_NBAND];           /* lavender (mk_ispwait.py): each band's time in the last frame */
/* lavender (mk_fitweight.py): an enlargement's rows by weight: a Gold band 100, a Silver one s_fit_ewt (0: equal parts) */
static uint32_t s_fit_ewt = %d, s_fit_us[ISP_NBAND];
extern "C" bool lv_neon_fit_span(const uint8_t *sy, const uint8_t *sc, uint8_t *dy, uint8_t *dc, const uint32_t g[8], uint32_t k0,
    uint32_t a0, uint32_t a1, uint32_t n);
''' % EWT),
    ('''	if (s_fit.on) {
		(void)lv_neon_fit_part(s_fit.s[0], s_fit.s[1], s_fit.d[0], s_fit.d[1], s_fit.g, k, s_job.bands);
		return;
	}
''', '''	if (s_fit.on) {                         /* (mk_fitweight.py) */
		const uint32_t n = s_job.bands;
		uint32_t tw = 0, a0 = 0, a1 = 0;
		for (uint32_t i = 0; i < n; i++) {
			const uint32_t wt = i < s_cam_gold || s_fit_ewt == 0 ? 100 : s_fit_ewt;
			tw += wt;
			a0 += i < k ? wt : 0;
			a1 += i <= k ? wt : 0;
		}
		(void)lv_neon_fit_span(s_fit.s[0], s_fit.s[1], s_fit.d[0], s_fit.d[1], s_fit.g, k, a0, a1, tw);
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		s_fit_us[k & (ISP_NBAND - 1)] = (uint32_t)(ns / 1000);
		return;
	}
'''),
    ('''	PE_parse_boot_argn("lv_cam_ewt", &s_cam_ewt, sizeof(s_cam_ewt));
''', '''	PE_parse_boot_argn("lv_cam_ewt", &s_cam_ewt, sizeof(s_cam_ewt));
	PE_parse_boot_argn("lv_fit_ewt", &s_fit_ewt, sizeof(s_fit_ewt));        /* (mk_fitweight.py) */
	s_fit_ewt = s_fit_ewt > 200 ? 200 : s_fit_ewt;
'''),
    ('''			s_pp.a1_sum = s_pp.a2_sum = s_pp.q_sum = s_pp.c_sum = s_pp.f_sum = s_pp.w_sum2 = 0;
''', '''			s_pp.a1_sum = s_pp.a2_sum = s_pp.q_sum = s_pp.c_sum = s_pp.f_sum = s_pp.w_sum2 = 0;
			LOG("pano pipe: enlargement by band %u %u %u %u %u us (a Silver band's weight %u)", s_fit_us[0], s_fit_us[1],
			    s_fit_us[2], s_fit_us[3], s_fit_us[4], s_fit_ewt);   /* (mk_fitweight.py) the last frame's */
'''),
])
print('mk_fitweight: ok')
