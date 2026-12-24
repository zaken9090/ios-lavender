"""lavender DIAG (test branch only): who reads a camera picture while it is written.

The user's video of Panorama's preview (2026-12-24): for a few frames a part of the picture is older, behind a straight
line along the sensor's rows, at 40-65 % of the picture. Two hand-overs read a picture row by row:
  1. the CPP reads the hardware preview's ring buffer (13-18 ms into the tick in Panorama: after the pipe's noise
     reduction) - does VFE0 write that buffer meanwhile?
  2. the scaler (mediaserverd turns the preview) reads the surface the CPP wrote - does the CPP write it again
     meanwhile?
Counted here, each hit told (the first 40), totals every 300 hardware frames:
  LV ISP: DIAG tear: ...
Also: start-of-frame interrupts that came with the end of frame in one status word, and their odd distances.
And what the picture holds, whoever is at fault: a signature of every row (64 bytes of it; the noise makes it one of a
kind) of the hardware frame as the tick takes it, of the same buffer when the CPP is done, and of the CPP's picture
as the scaler reads it. Rows whose signature is that of one of the six pictures before: an old picture's rows.
And a step of the brightness along the rows against the picture before (blocks of 16 rows; four blocks alike on each
side, 12 % between the sides): a setting that took hold in the middle of a frame. Every change of the sensor's and the
digital gain is told with its frame (the first 300).

The raw frame (the RDI's) gets the same two looks (lv_diag_raw=1), and so do Panorama's 12 MP picture as the pipe
made it and the pictures the Camera application's reductions read (4032, 1008 and 504 wide).

usage: python mk_diag_tearwho.py XNU_TREE (after mk_vfepp.py)
"""
import sys


def edit(f, pairs):
    p = sys.argv[1] + f
    s = open(p, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, 'w', newline='\n').write(s)


edit('/bsd/dev/sweet_cam.c', [
    ('''static volatile uint32_t vf_latest = ~0u, vf_hold = ~0u, vf_seq;
''', '''static volatile uint32_t vf_latest = ~0u, vf_hold = ~0u, vf_seq;
/* DIAG (mk_diag_tearwho.py): how often each buffer was begun; start-of-frame interrupts together with an end, odd gaps */
static volatile uint32_t vf_dg_wn[VF_NB], vf_dg_coal, vf_dg_odd, vf_dg_held;
static uint64_t vf_dg_sof;
/* marks in the buffer given at a start of frame, in 16 luma rows from its first to one of its last; at that frame's
 * end: the first row of them that is written (the frame went over to this buffer there, in its middle): [0] the top
 * one (all of it written, or the next frame has begun), [1..15], [16] none: the buffer waits for the next frame, as
 * it should. The raw path: frames, and those whose given buffer has its end written.
 * lv_cam_poll_us: the live thread's sleep between two looks at the status (2000) */
#define VF_DG_MARK      0x5aa5c33c0ff0a55aull
#define VF_DG_NM        16u
static volatile uint32_t vf_dg_mk[VF_DG_NM + 1], cam_dg_rdi[2];
static uint32_t vf_dg_mkbuf = ~0u, cam_dg_poll = 2000;
extern void delay_for_interval(uint32_t interval, uint32_t scale_factor);

static vm_offset_t
vf_dg_at(uint32_t i, uint32_t k)
{
	return vf_va[i] + (k ? (vm_offset_t)vf_w * ((vf_h - 24) * k / (VF_DG_NM - 1)) + 64 : 0);
}

static void
vf_dg_put(uint32_t i)
{
	for (uint32_t k = 0; k < VF_DG_NM; k++) {
		const vm_offset_t p = vf_dg_at(i, k);
		*(volatile uint64_t *)p = VF_DG_MARK;
		sweet_dcache_flush(p & ~(vm_offset_t)63, 64);
	}
	vf_dg_mkbuf = i;
}

static void
vf_dg_look(void)
{
	if (vf_dg_mkbuf >= VF_NB) {
		return;
	}
	uint32_t first = VF_DG_NM;
	for (uint32_t k = 0; k < VF_DG_NM && first == VF_DG_NM; k++) {
		const vm_offset_t p = vf_dg_at(vf_dg_mkbuf, k);
		sweet_dcache_flush(p & ~(vm_offset_t)63, 64);
		if (*(volatile uint64_t *)p != VF_DG_MARK) {
			first = k;
		}
	}
	vf_dg_mk[first]++;
	vf_dg_mkbuf = ~0u;
}
'''),
    ('''	if ((s0 & (1u << 11)) && vf_ydone && vf_cur < VF_NB) {  /* Y and CbCr of the frame are in its buffer */
''', '''	if ((s0 & (1u << 11)) && vf_ydone && vf_cur < VF_NB) {  /* Y and CbCr of the frame are in its buffer */
		vf_dg_look();                           /* DIAG (mk_diag_tearwho.py) */
'''),
    ('''		vf_wm_next(cr_vfe, 2, vf_pa[vf_prog], vf_w * vf_h);                     /* (mk_vfepp.py) */
''', '''		vf_dg_put(vf_prog);                     /* DIAG (mk_diag_tearwho.py) */
		vf_wm_next(cr_vfe, 2, vf_pa[vf_prog], vf_w * vf_h);                     /* (mk_vfepp.py) */
'''),
    ('''		}
		IOSleep(2);
	}
	c2_stop();                              /* lavender (mk_cam2.py) */
''', '''		}
		if (cam_dg_poll >= 2000) {              /* DIAG (mk_diag_tearwho.py) */
			IOSleep(2);
		} else {
			delay_for_interval(cam_dg_poll < 100 ? 100 : cam_dg_poll, 1000);
		}
	}
	c2_stop();                              /* lavender (mk_cam2.py) */
'''),
    ('''	(void)PE_parse_boot_argn("lv_rdi_pp", &cam_rdi_pp, sizeof(cam_rdi_pp));    /* lavender (mk_vfepp.py) */
''', '''	(void)PE_parse_boot_argn("lv_rdi_pp", &cam_rdi_pp, sizeof(cam_rdi_pp));    /* lavender (mk_vfepp.py) */
	(void)PE_parse_boot_argn("lv_cam_poll_us", &cam_dg_poll, sizeof(cam_dg_poll));     /* DIAG (mk_diag_tearwho.py) */
'''),
    ('''		if (s0 & (1u << 8)) {
			done++;
			if (cr_nb > 1 && cam_buf_marked(bcur)) {
''', '''		if (s0 & (1u << 8)) {
			done++;
			if (cr_nb > 1 && done > 4) {            /* DIAG (mk_diag_tearwho.py) */
				cam_dg_rdi[0]++;
				cam_dg_rdi[1] += !cam_buf_marked(bprog);
			}
			if (cr_nb > 1 && cam_buf_marked(bcur)) {
'''),
    ('''		vf_cur = vf_prog;
		vf_prog = vf_next(vf_cur);
''', '''		vf_cur = vf_prog;
		{                                       /* DIAG (mk_diag_tearwho.py) */
			const uint64_t now = mach_absolute_time();
			uint64_t ns = 0;
			absolutetime_to_nanoseconds(now - vf_dg_sof, &ns);
			if (vf_dg_sof != 0 && (ns < 20000000ull || ns > 45000000ull)) {
				vf_dg_odd++;
			}
			vf_dg_sof = now;
			if (s0 & (1u << 11)) {
				vf_dg_coal++;
			}
			if (vf_cur < VF_NB) {
				vf_dg_wn[vf_cur]++;
				if (vf_cur == vf_hold) {
					vf_dg_held++;           /* the buffer LavenderIsp holds is written from now on */
				}
			}
		}
		vf_prog = vf_next(vf_cur);
'''),
    ('''	*pa = vf_pa[l];
	*w = vf_w;
	*h = vf_h;
	*seq = vf_seq;
	return 0;
}
''', '''	*pa = vf_pa[l];
	*w = vf_w;
	*h = vf_h;
	*seq = vf_seq;
	return 0;
}

/* DIAG (mk_diag_tearwho.py): how often the buffer at pa was begun; *cur: it is written now; st: coalesced, odd, held */
uint32_t lv_cam_vfe_wn(uint64_t pa, uint32_t *cur, uint32_t st[22]);
uint32_t
lv_cam_vfe_wn(uint64_t pa, uint32_t *cur, uint32_t st[22])
{
	st[0] = vf_dg_coal;
	st[1] = vf_dg_odd;
	st[2] = vf_dg_held;
	for (uint32_t i = 0; i <= VF_DG_NM; i++) {
		st[5 + i] = vf_dg_mk[i];
	}
	st[3] = cam_dg_rdi[0];
	st[4] = cam_dg_rdi[1];
	for (uint32_t i = 0; i < vf_nb && i < VF_NB; i++) {
		if (vf_pa[i] == pa) {
			*cur = vf_cur == i;
			return vf_dg_wn[i];
		}
	}
	*cur = 0;
	return 0;
}
'''),
])

edit('/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''extern "C" int lv_cam_vfe_frame(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *seq);
''', '''extern "C" int lv_cam_vfe_frame(uint64_t *pa, uint32_t *w, uint32_t *h, uint32_t *seq);
/* DIAG (mk_diag_tearwho.py) */
extern "C" uint32_t lv_cam_vfe_wn(uint64_t pa, uint32_t *cur, uint32_t st[22]);
extern "C" {
volatile uint64_t lv_diag_cpp_dst, lv_diag_cpp_last;   /* the surface the CPP writes now (0: none), wrote last */
volatile uint32_t lv_diag_cpp_begins, lv_diag_m2s_hits, lv_diag_m2s_reads;
}
#define DG_ROWS 1600u
#define DG_KEEP 6u
struct dg_sig {
	uint64_t key;
	uint32_t n, h, set, live;
	uint32_t r[DG_ROWS];
	uint16_t m[DG_ROWS];                    /* the 64 bytes' sum */
};
static uint32_t s_dg_gain32, s_dg_dgain, s_dg_step[7], s_dg_stold[7];
static struct dg_sig s_dg_sig[7][DG_KEEP];
static uint32_t s_dg_n[7], s_dg_part[7], s_dg_whole[7], s_dg_told[7], s_dg_tmp[DG_ROWS], s_dg_moved;
static uint64_t s_dg_live[7];
static const char *const s_dg_name[7] = { "VFE0's frame as taken", "the CPP's picture at the scaler", "the raw frame",
	"the 12 MP picture as made", "the 12 MP picture at the scaler", "the 1008 wide picture at the scaler",
	"the 504 wide picture at the scaler" };

/* 4 x 16 bytes of a row at 1/8, 3/8, 5/8, 7/8 of it; 0: all of them one value */
static uint32_t
dg_row(const uint8_t *p, uint32_t w, uint16_t *sum = NULL)
{
	uint64_t h = 0x9e3779b97f4a7c15ull, first = 0;
	uint32_t sm = 0;
	bool flat = true;
	for (uint32_t k = 0; k < 4; k++) {
		const uint8_t *q = p + (((uint64_t)(w - 16) * (2 * k + 1) / 8) & ~15ull);
		uint64_t a, b;
		memcpy(&a, q, 8);
		memcpy(&b, q + 8, 8);
		if (k == 0) {
			first = a;
		}
		flat = flat && a == first && b == first;
		for (uint32_t i = 0; i < 16; i++) {
			sm += q[i];
		}
		h = (h ^ a) * 0xff51afd7ed558ccdull;
		h ^= h >> 29;
		h = (h ^ b) * 0xc4ceb9fe1a85ec53ull;
		h ^= h >> 31;
	}
	if (sum != NULL) {
		*sum = (uint16_t)sm;
	}
	if (flat && first == (first & 0xff) * 0x0101010101010101ull) {
		return 0;
	}
	return (uint32_t)(h ^ (h >> 32)) | 1;
}

extern "C" void
lv_diag_rows(uint32_t where, uint64_t key, const uint8_t *y, uint32_t bpr, uint32_t w, uint32_t h)
{
	if (h > DG_ROWS) {                      /* (12 MP: every second row) */
		h /= 2;
		bpr *= 2;
	}
	if (where > 6 || h > DG_ROWS || h < 256 || w < 320) {
		return;
	}
	const uint32_t n = ++s_dg_n[where];
	struct dg_sig *const me = &s_dg_sig[where][n % DG_KEEP];
	me->set = 0;
	me->key = key;
	me->n = n;
	me->h = h;
	me->live = 0;
	for (uint32_t i = 0; i < h; i++) {
		me->r[i] = dg_row(y + (uint64_t)i * bpr, w, &me->m[i]);
		me->live += me->r[i] != 0;
	}
	s_dg_live[where] += me->live;
	{
		/* the brightness of blocks of 16 rows against the picture before, x1024 */
		const struct dg_sig *const o = &s_dg_sig[where][(n + DG_KEEP - 1) % DG_KEEP];
		const uint32_t nb = h / 16;
		static uint32_t q[DG_ROWS / 16];
		for (uint32_t k = 0; o->set != 0 && o->h == h && k < nb; k++) {
			uint32_t a = 0, b = 0;
			for (uint32_t i = 16 * k; i < 16 * k + 16; i++) {
				a += me->m[i];
				b += o->m[i];
			}
			q[k] = a < 4096 || b < 4096 ? 0 : (uint32_t)(((uint64_t)a << 10) / b);  /* (darker than 4 of 255: no say) */
		}
		uint32_t bk = 0, bd = 0, ba = 0, bb = 0;
		for (uint32_t k = 4; o->set != 0 && o->h == h && k + 4 <= nb; k++) {
			uint32_t sa = 0, sb = 0, lo_a = ~0u, hi_a = 0, lo_b = ~0u, hi_b = 0;
			for (uint32_t i = 0; i < 4; i++) {
				const uint32_t x = q[k - 4 + i], z = q[k + i];
				sa += x;
				sb += z;
				lo_a = MIN(lo_a, x);
				hi_a = MAX(hi_a, x);
				lo_b = MIN(lo_b, z);
				hi_b = MAX(hi_b, z);
			}
			if (lo_a == 0 || lo_b == 0) {
				continue;
			}
			sa /= 4;
			sb /= 4;
			const uint32_t d = sa > sb ? sa - sb : sb - sa;
			if (d * 100 > 12 * MIN(sa, sb) && (hi_a - lo_a) * 100 < 5 * sa && (hi_b - lo_b) * 100 < 5 * sb && d > bd) {
				bd = d;
				bk = k;
				ba = sa;
				bb = sb;
			}
		}
		if (bd != 0) {
			s_dg_step[where]++;
			if (s_dg_stold[where] < 60) {
				s_dg_stold[where]++;
				LOG("DIAG tear: %s: picture %u: a step of the brightness at row %u of %u: x%u.%02u above, x%u.%02u below "
				    "(against the picture before); sensor gain %u/32, digital %u/256", s_dg_name[where], n, bk * 16, h, ba >> 10, (ba & 1023) * 100 / 1024, bb >> 10, (bb & 1023) * 100 / 1024,
				    s_dg_gain32, s_dg_dgain);
				if (s_dg_stold[where] <= 16) {
					char t[400];
					uint32_t at = 0;
					for (uint32_t k = 0; k < nb && at + 5 < sizeof(t); k++) {
						at += (uint32_t)snprintf(t + at, sizeof(t) - at, "%u ", q[k] * 100 / 1024);
					}
					LOG("DIAG tear:   blocks of 16 rows, %% of the picture before: %s", t);
				}
			}
		}
	}
	for (uint32_t k = 1; k < DG_KEEP; k++) {
		const struct dg_sig *const o = &s_dg_sig[where][(n + DG_KEEP - k) % DG_KEEP];
		if (o->set == 0 || o->h != h) {
			continue;
		}
		uint32_t run = 0, best = 0, b0 = 0, eq = 0;
		for (uint32_t i = 0; i < h; i++) {
			if (me->r[i] != 0 && me->r[i] == o->r[i]) {
				eq++;
				if (++run > best) {
					best = run;
					b0 = i + 1 - run;
				}
			} else if (me->r[i] != 0 || o->r[i] != 0) {
				run = 0;
			}
		}
		if (best < 32) {
			continue;
		}
		const bool whole = eq + 64 >= me->live;
		if (whole) {
			s_dg_whole[where]++;
		} else {
			s_dg_part[where]++;
		}
		if (s_dg_told[where] < (whole ? 6u : 16u)) {
			s_dg_told[where]++;
			LOG("DIAG tear: %s: picture %u: rows %u..%u of %u (%u rows in all, %u with detail) are those of picture %u, "
			    "%s buffer%s", s_dg_name[where], n, b0, b0 + best - 1, h, eq,
			    me->live, o->n, o->key == key ? "the same" : "another", whole ? " (the whole picture)" : "");
		}
	}
	me->set = 1;
}

/* the frame taken last, read again: which rows changed */
static void
dg_again(const uint8_t *y, uint32_t bpr, uint32_t w, uint32_t h, uint32_t seq)
{
	const struct dg_sig *const me = &s_dg_sig[0][s_dg_n[0] % DG_KEEP];
	if (me->set == 0 || me->h != h || h > DG_ROWS) {
		return;
	}
	uint32_t a = ~0u, b = 0, n = 0;
	for (uint32_t i = 0; i < h; i++) {
		s_dg_tmp[i] = dg_row(y + (uint64_t)i * bpr, w);
		if (s_dg_tmp[i] != me->r[i]) {
			a = MIN(a, i);
			b = i;
			n++;
		}
	}
	if (n != 0) {
		static uint32_t told;
		s_dg_moved++;
		if (told < 48) {
			told++;
			LOG("DIAG tear: VFE0's frame %u changed while the tick had it: %u rows, %u..%u of %u", seq, n, a, b, h);
		}
	}
}
'''),
    ('''	if (lv_cam_vfe_frame(&pa, &fw, &fh, &seq) != 0 || fw != sw || fh != sh + spare) {
		s_vfe_neon++;
		return false;
	}
''', '''	if (lv_cam_vfe_frame(&pa, &fw, &fh, &seq) != 0 || fw != sw || fh != sh + spare) {
		s_vfe_neon++;
		return false;
	}
	static uint32_t dg_seq = ~0u;
	const bool dg_new = dg_seq != seq;
	dg_seq = seq;
	uint32_t dg_c0 = 0, dg_st[22];           /* DIAG (mk_diag_tearwho.py) */
	const uint32_t dg_w0 = lv_cam_vfe_wn(pa, &dg_c0, dg_st);
	const uint64_t dg_t0 = mach_absolute_time();
'''),
    ('''	static uint64_t faded_pa;               /* (mk_darkfade.py) a frame taken twice is done once */
''', '''	{                                       /* DIAG (mk_diag_tearwho.py): the gains' changes */
		static uint32_t told;
		const uint32_t g32 = lv_cam_gain32();
		if ((g32 != s_dg_gain32 || s_cam_dg != s_dg_dgain) && told < 300) {
			told++;
			LOG("DIAG tear: frame %u (VFE0's %u): sensor gain %u -> %u /32, digital %u -> %u /256", s_dg_n[0] + 1, seq,
			    s_dg_gain32, g32, s_dg_dgain, (uint32_t)s_cam_dg);
		}
		s_dg_gain32 = g32;
		s_dg_dgain = (uint32_t)s_cam_dg;
	}
	static uint32_t dg_raw = ~0u;           /* lv_diag_raw=1: the raw frame too (2 ms a frame) */
	if (dg_raw == ~0u) {
		dg_raw = 0;
		(void)PE_parse_boot_argn("lv_diag_raw", &dg_raw, sizeof(dg_raw));
	}
	if (dg_raw != 0 && rh <= DG_ROWS) {     /* DIAG (mk_diag_tearwho.py): the raw frame */
		sweet_dcache_flush((vm_offset_t)raw, (unsigned)((uint64_t)rs * rh));
		lv_diag_rows(2, 0, raw, rs, rs, rh);
	}
	if (dg_new) {                           /* DIAG (mk_diag_tearwho.py): VFE0 wrote it behind the caches */
		sweet_dcache_flush((vm_offset_t)src, fw * sh);
		lv_diag_rows(0, pa, src, fw, sw, sh);
	}
	static uint64_t faded_pa;               /* (mk_darkfade.py) a frame taken twice is done once */
'''),
    ('''			cpp = lv_cam_cpp_begin(pl, st, sw, sh, s_cam_dg);
		} else {
			const uint32_t k = s_cpp_cur ^= 1;
''', '''			cpp = lv_cam_cpp_begin(pl, st, sw, sh, s_cam_dg);
			if (cpp) {                      /* DIAG (mk_diag_tearwho.py) */
				lv_diag_cpp_last = d->scanoutPhys;
				lv_diag_cpp_begins++;
				OSMemoryBarrier();
				lv_diag_cpp_dst = d->scanoutPhys;
			}
		} else {
			const uint32_t k = s_cpp_cur ^= 1;
'''),
    ('''	} else {
		direct = false;                 /* the frame as it is */
		if (cpp) {
			sweet_dcache_flush((vm_offset_t)srcc, fw * fh / 2);
		}
	}
''', '''	} else {
		direct = false;                 /* the frame as it is */
		if (cpp) {
			sweet_dcache_flush((vm_offset_t)srcc, fw * fh / 2);
		}
	}
	lv_diag_cpp_dst = 0;                    /* DIAG (mk_diag_tearwho.py) */
	{
		static uint32_t dg_n, dg_hits, dg_told;
		uint32_t c1 = 0, st1[22];
		const uint32_t w1 = lv_cam_vfe_wn(pa, &c1, st1);
		uint64_t ns = 0;
		absolutetime_to_nanoseconds(mach_absolute_time() - dg_t0, &ns);
		if (dg_new) {
			dg_again(src, fw, sw, sh, seq);
		}
		if (w1 != dg_w0 || dg_c0 || c1) {
			dg_hits++;
			if (dg_told < 40) {
				dg_told++;
				LOG("DIAG tear: VFE0 wrote the buffer the CPP read: frame %u, begun %u -> %u times, written now %u / %u, "
				    "%llu us after it was taken (direct %d, CPP %d)", seq, dg_w0, w1, dg_c0, c1, ns / 1000, direct, cpp);
			}
		}
		if (++dg_n % 300 == 0) {
			LOG("DIAG tear: %u hardware frames: VFE0 under the CPP %u; the scaler read %u camera surfaces, %u of them while "
			    "the CPP wrote; start of frame with an end %u, odd gaps %u, held buffer begun %u; this one %llu us (direct %d, "
			    "CPP %d)", dg_n, dg_hits, lv_diag_m2s_reads, lv_diag_m2s_hits, st1[0], st1[1], st1[2], ns / 1000, direct, cpp);
			LOG("DIAG tear: rows: VFE0's frames %u (old rows in %u, whole again %u, changed in the tick's hands %u, %llu "
			    "rows with detail a frame); the CPP's pictures at the scaler %u (old rows in %u, whole again %u, %llu rows)",
			    s_dg_n[0], s_dg_part[0], s_dg_whole[0], s_dg_moved, s_dg_n[0] ? s_dg_live[0] / s_dg_n[0] : 0, s_dg_n[1],
			    s_dg_part[1], s_dg_whole[1], s_dg_n[1] ? s_dg_live[1] / s_dg_n[1] : 0);
			LOG("DIAG tear: 12 MP: made %u (old rows in %u, whole again %u), at the scaler %u (%u, %u); 1008 wide at the scaler %u "
			    "(%u, %u); 504 wide %u (%u, %u)", s_dg_n[3], s_dg_part[3], s_dg_whole[3], s_dg_n[4], s_dg_part[4], s_dg_whole[4],
			    s_dg_n[5], s_dg_part[5], s_dg_whole[5], s_dg_n[6], s_dg_part[6], s_dg_whole[6]);
			LOG("DIAG tear: marks: the buffer given at a start of frame, at that frame's end: untouched %u; written from the top %u; "
			    "from a 16th on: %u %u %u %u %u %u %u %u %u %u %u %u %u %u %u; raw frames %u, the frame's end in the given buffer %u",
			    st1[21], st1[5], st1[6], st1[7], st1[8], st1[9], st1[10], st1[11], st1[12], st1[13], st1[14], st1[15], st1[16],
			    st1[17], st1[18], st1[19], st1[20], st1[3], st1[4]);
			LOG("DIAG tear: steps of the brightness: VFE0's frames %u, the CPP's pictures %u, raw frames %u of %u (old rows in "
			    "%u, whole again %u)", s_dg_step[0], s_dg_step[1], s_dg_step[2], s_dg_n[2], s_dg_part[2], s_dg_whole[2]);
		}
	}
'''),
])

edit('/iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''	s_pp.f_sum += f1 - f0;
	s_pp.w_sum2 += mach_absolute_time() - f1;
''', '''	s_pp.f_sum += f1 - f0;
	s_pp.w_sum2 += mach_absolute_time() - f1;
	lv_diag_rows(3, (uint64_t)(uintptr_t)dv, dv + yp->offset, yp->bytesPerRow, W, H);      /* DIAG (mk_diag_tearwho.py) */
'''),
])

edit('/iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''			d.va = db;
		}
		uint64_t t1 = mach_absolute_time();
''', '''			d.va = db;
		}
		if (s.kind == M2_YUV420 && s.s->planeCount >= 2 && !(s.w >= 1200 && s.h <= 1600)) {     /* DIAG (mk_diag_tearwho.py) */
			lv_diag_rows(s.h > 1600 ? 4 : s.h > 600 ? 5 : 6, (uint64_t)(uintptr_t)s.s, s.va + s.s->planes[0].offset,
			    s.s->planes[0].bytesPerRow, s.w, s.h);
		}
		uint64_t t1 = mach_absolute_time();
'''),
    ('''extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */
''', '''extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */
/* DIAG (mk_diag_tearwho.py), LavenderIsp.cpp */
extern "C" volatile uint64_t lv_diag_cpp_dst, lv_diag_cpp_last;
extern "C" volatile uint32_t lv_diag_cpp_begins, lv_diag_m2s_hits, lv_diag_m2s_reads;
extern "C" void lv_diag_rows(uint32_t where, uint64_t key, const uint8_t *y, uint32_t bpr, uint32_t w, uint32_t h);
'''),
    ('''		if (fast != 0 && cva == NULL) {         /* (mk_m2sfast.py) read through this mapping: flushed */
''', '''		if (dg_cam && cva != NULL && s.s->planeCount >= 2) {    /* DIAG (mk_diag_tearwho.py) */
			lv_diag_rows(1, dg_sp, cva + s.s->planes[0].offset, s.s->planes[0].bytesPerRow, s.w, s.h);
		}
		if (fast != 0 && cva == NULL) {         /* (mk_m2sfast.py) read through this mapping: flushed */
'''),
    ('''		if (s.s->gpuPool && s.s->scanoutPhys != 0 && s.s->memory != NULL && s.s->memory->getLength() < (1ull << 31)) {
			cva = (uint8_t *)topaz_gpu_pool_cached(s.s->scanoutPhys);    /* the GPU pool's cacheable view, invalidated */
''', '''		/* DIAG (mk_diag_tearwho.py): does the CPP write this source while it is read? */
		const uint64_t dg_sp = s.s->gpuPool ? s.s->scanoutPhys : 0;
		const uint32_t dg_n0 = lv_diag_cpp_begins;
		const bool dg_b0 = dg_sp != 0 && lv_diag_cpp_dst == dg_sp;
		const bool dg_cam = dg_sp != 0 && lv_diag_cpp_last != 0 && s.kind == M2_YUV420;
		if (s.s->gpuPool && s.s->scanoutPhys != 0 && s.s->memory != NULL && s.s->memory->getLength() < (1ull << 31)) {
			cva = (uint8_t *)topaz_gpu_pool_cached(s.s->scanoutPhys);    /* the GPU pool's cacheable view, invalidated */
'''),
    ('''		sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
		if (pk == NULL && s.kind != M2_BGRA && d.kind != M2_BGRA) {
''', '''		if (dg_cam) {                           /* DIAG (mk_diag_tearwho.py) */
			static uint32_t told;
			const bool b1 = lv_diag_cpp_dst == dg_sp, again = lv_diag_cpp_begins != dg_n0 && lv_diag_cpp_last == dg_sp;
			lv_diag_m2s_reads++;
			if (dg_b0 || b1 || again) {
				lv_diag_m2s_hits++;
				if (told < 40) {
					told++;
					LOG("DIAG tear: the scaler read surface %u while the CPP wrote it (at the start %d, at the end %d, begun "
					    "meanwhile %d)", sid, dg_b0, b1, again);
				}
			}
		}
		sweet_dcache_flush((vm_offset_t)d.va, d.s->allocSize);
		if (pk == NULL && s.kind != M2_BGRA && d.kind != M2_BGRA) {
'''),
])
print('mk_diag_tearwho: ok')
