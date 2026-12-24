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

usage: python mk_diag_tearwho.py XNU_TREE (after mk_bandjob.py)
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
uint32_t lv_cam_vfe_wn(uint64_t pa, uint32_t *cur, uint32_t st[3]);
uint32_t
lv_cam_vfe_wn(uint64_t pa, uint32_t *cur, uint32_t st[3])
{
	st[0] = vf_dg_coal;
	st[1] = vf_dg_odd;
	st[2] = vf_dg_held;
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
extern "C" uint32_t lv_cam_vfe_wn(uint64_t pa, uint32_t *cur, uint32_t st[3]);
extern "C" {
volatile uint64_t lv_diag_cpp_dst, lv_diag_cpp_last;   /* the surface the CPP writes now (0: none), wrote last */
volatile uint32_t lv_diag_cpp_begins, lv_diag_m2s_hits, lv_diag_m2s_reads;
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
	uint32_t dg_c0 = 0, dg_st[3];           /* DIAG (mk_diag_tearwho.py) */
	const uint32_t dg_w0 = lv_cam_vfe_wn(pa, &dg_c0, dg_st);
	const uint64_t dg_t0 = mach_absolute_time();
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
		uint32_t c1 = 0, st1[3];
		const uint32_t w1 = lv_cam_vfe_wn(pa, &c1, st1);
		uint64_t ns = 0;
		absolutetime_to_nanoseconds(mach_absolute_time() - dg_t0, &ns);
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
			    "the CPP wrote; start of frame with an end %u, odd gaps %u, held buffer begun %u; this one %llu us", dg_n,
			    dg_hits, lv_diag_m2s_reads, lv_diag_m2s_hits, st1[0], st1[1], st1[2], ns / 1000);
		}
	}
'''),
])

edit('/iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */
''', '''extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */
/* DIAG (mk_diag_tearwho.py), LavenderIsp.cpp */
extern "C" volatile uint64_t lv_diag_cpp_dst, lv_diag_cpp_last;
extern "C" volatile uint32_t lv_diag_cpp_begins, lv_diag_m2s_hits, lv_diag_m2s_reads;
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
