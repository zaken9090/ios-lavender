"""lavender: a fit job's band count is its own, not the conversion's.

The band threads do two kinds of job: the conversion of a frame (its description s_job, the tick's) and the fit jobs
(s_fit: an enlargement, a flush, the dark tones' fade), which Panorama's pipe posts from its own thread while the tick
goes on with the preview. A fit job put its number of bands into s_job.bands for its time, and a band thread asks
"is my band one of them" there when it wakes. But the tick writes s_job.bands too, without the band threads' lock:
1 at the end of every hardware preview. When that fell between the pipe's post and a Silver thread's wake, the thread
skipped its band: its rows of the 12 MP picture stayed as they were at the surface's last use (measured: 33 of 1424
pictures the Camera application read had one or two such bands, each exactly an enlargement band: rows 40-55, 55-70,
70-85 %). Camera makes the picture in Panorama's strip out of them: vertical tears when the phone moves. Likelier in
dim light, where the fade moves the preview's end onto the pipe's enlargement.

Now a fit job keeps its band count in s_fit (written under the band threads' lock, with the rest of the job), and the
band threads read it there. lv_fit_own=0: in s_job.bands, as before.

usage: python mk_fitbands.py XNU_TREE (after mk_bandjob.py)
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
    ('''	uint32_t fade;                  /* (mk_darkfadepar.py) not 0: the dark fade - s[0] luma, d[0] chroma, g: w, h, lo, hi */
} s_fit;
''', '''	uint32_t fade;                  /* (mk_darkfadepar.py) not 0: the dark fade - s[0] luma, d[0] chroma, g: w, h, lo, hi */
	uint32_t bands;                 /* (mk_fitbands.py) the job's bands: the caller's and the band threads' */
} s_fit;

/*
 * lavender (mk_fitbands.py): a fit job's band count. It stood in s_job.bands for the job's time, and the tick writes
 * that (1 after every hardware preview) while Panorama's pipe has a job with the band threads: a thread that woke
 * just then skipped its band. lv_fit_own=0: as before.
 */
static uint32_t s_fit_own = 1;

static inline uint32_t
isp_fit_bands(void)
{
	return s_fit_own ? s_fit.bands : s_job.bands;
}
'''),
    ('''		const uint32_t n = s_job.bands, pairs = s_fit.g[1] / 2;
''', '''		const uint32_t n = isp_fit_bands(), pairs = s_fit.g[1] / 2;     /* (mk_fitbands.py) */
'''),
    ('''		const uint32_t n = s_job.bands, part = (s_fit.len / n + 63) & ~63u, at = MIN(part * k, s_fit.len);
''', '''		const uint32_t n = isp_fit_bands(), part = (s_fit.len / n + 63) & ~63u, at = MIN(part * k, s_fit.len);
'''),
    ('''	if (s_fit.on) {                         /* (mk_fitweight.py) */
		const uint32_t n = s_job.bands;
''', '''	if (s_fit.on) {                         /* (mk_fitweight.py) */
		const uint32_t n = isp_fit_bands();
'''),
    ('''		if (k < s_job.bands) {
			isp_band_timed(k);
''', '''		if (k < (s_fit.on ? isp_fit_bands() : s_job.bands)) {    /* (mk_fitbands.py) */
			isp_band_timed(k);
'''),
    ('''	const uint32_t bands_was = s_job.bands;
	s_fit.on = true;
	s_job.bands = MIN(workers + 1, 8);
''', '''	const uint32_t bands_was = s_job.bands;
	s_fit.bands = MIN(workers + 1, 8);      /* (mk_fitbands.py) */
	s_fit.on = true;
	if (!s_fit_own) {
		s_job.bands = s_fit.bands;
	}
'''),
    ('''	s_fit.on = false;
	s_job.bands = bands_was;
''', '''	s_fit.on = false;
	if (!s_fit_own) {
		s_job.bands = bands_was;
	}
'''),
    ('''	PE_parse_boot_argn("lv_fit_ewt", &s_fit_ewt, sizeof(s_fit_ewt));        /* (mk_fitweight.py) */
''', '''	PE_parse_boot_argn("lv_fit_ewt", &s_fit_ewt, sizeof(s_fit_ewt));        /* (mk_fitweight.py) */
	PE_parse_boot_argn("lv_fit_own", &s_fit_own, sizeof(s_fit_own));        /* (mk_fitbands.py) */
'''),
])
print('mk_fitbands: ok')
