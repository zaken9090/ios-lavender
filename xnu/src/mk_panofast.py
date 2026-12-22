"""lavender: Panorama's 12 megapixel frames with less memory traffic (patch 1588; lv_pano_fast, default 7).

Panorama gave 22 frames a second: the second stage of its pipe (noise reduction 13 ms, enlargement to 4032x3024
21 ms, then 9 ms to write the 18 MB result out of the cache, on one thread) took 43-47 ms a frame. And for every frame
Camera asks the scaler for a small copy, for which the scaler first copied all 18 MB into its own buffer (16 ms),
though a frame this large is ordinary cached kernel memory (only frames up to 16 MB come from the GPU pool).

bit 0: the result is written out of the cache by the band threads, as the other large flushes are.
bit 1: the first stage does not drop its buffer from the cache before the develop: nothing is dirty there (the fade's
       lines were written out), and the lines are dropped after the hardware has written anyway.
bit 2: the scaler reads a source that is ordinary cached memory where it is.

The pipe's log line now names the parts of both stages.

usage: python mk_panofast.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, subs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (rel, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''	uint64_t a_sum, b_sum, w_sum;
	uint32_t n;
} s_pp;''', '''	uint64_t a_sum, b_sum, w_sum;
	uint64_t q_sum, c_sum, f_sum;   /* (mk_panofast.py) B: the wait for the CPP, its run, the enlargement */
	uint32_t n;
} s_pp;

/* lavender (mk_panofast.py): lv_pano_fast: 1 the result flushed by the band threads, 2 no flush before the develop */
static uint32_t
isp_pano_fast(void)
{
	static uint32_t on = ~0u;
	if (on == ~0u) {
		uint32_t v = 7;
		PE_parse_boot_argn("lv_pano_fast", &v, sizeof(v));
		on = v;
	}
	return on;
}
static void isp_flush(const uint8_t *va, uint32_t len);'''),
    ('''	isp_cpp_take();                         /* the strengths are the CPP's too: set and put back inside */
	lv_cam_cpp_strength(pct[0], pct[1], pct[2]);
	const bool ok = s_cpp_begin_raw(pl, st, w, h, s_cam_dg) && s_cpp_end_raw();
	lv_cam_cpp_strength(100, 100, 100);
	isp_cpp_give();
''', '''	const uint64_t q0 = mach_absolute_time();
	isp_cpp_take();                         /* the strengths are the CPP's too: set and put back inside */
	const uint64_t c0 = mach_absolute_time();
	lv_cam_cpp_strength(pct[0], pct[1], pct[2]);
	const bool ok = s_cpp_begin_raw(pl, st, w, h, s_cam_dg) && s_cpp_end_raw();
	lv_cam_cpp_strength(100, 100, 100);
	isp_cpp_give();
	const uint64_t f0 = mach_absolute_time();
	s_pp.q_sum += c0 - q0;
	s_pp.c_sum += f0 - c0;
'''),
    ('''	if (!isp_fit(p + ux, pc + ux, dv + yp->offset, dv + cp->offset, g)) {
		return false;
	}
	sweet_dcache_flush((vm_offset_t)(dv + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	return true;
}

/* A: the frame developed into buffer job, its darks faded */''', '''	if (!isp_fit(p + ux, pc + ux, dv + yp->offset, dv + cp->offset, g)) {
		return false;
	}
	const uint64_t f1 = mach_absolute_time();
	if (isp_pano_fast() & 1) {              /* by the band threads */
		isp_flush(dv + yp->offset, (uint32_t)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height - yp->offset));
	} else {
		sweet_dcache_flush((vm_offset_t)(dv + yp->offset), (unsigned)(cp->offset + (uint64_t)cp->bytesPerRow * cp->height -
		    yp->offset));
	}
	s_pp.f_sum += f1 - f0;
	s_pp.w_sum2 += mach_absolute_time() - f1;
	if (s_pp.n == 1) {
		LOG("pano pipe: %ux%u (%u used) -> %ux%u, %u band threads", w, h, uw, W, H, s_band_threads);
	}
	return true;
}

/* A: the frame developed into buffer job, its darks faded */'''),
    ('''	uint64_t q_sum, c_sum, f_sum;   /* (mk_panofast.py) B: the wait for the CPP, its run, the enlargement */
''', '''	uint64_t q_sum, c_sum, f_sum;   /* (mk_panofast.py) B: the wait for the CPP, its run, the enlargement */
	uint64_t w_sum2;                /* and the flush of the result */
	uint64_t a1_sum, a2_sum;        /* A: the develop itself, the fade of the darks */
'''),
    ('''	const uint32_t k = s_pp.job, at = s_pp.at, len = s_pp.at + s_pp.stride * s_pp.oh / 2;
	sweet_dcache_flush((vm_offset_t)s_pp.dva[k], len);
''', '''	const uint32_t k = s_pp.job, at = s_pp.at, len = s_pp.at + s_pp.stride * s_pp.oh / 2;
	if (!(isp_pano_fast() & 2)) {           /* (mk_panofast.py) nothing dirty there: the fade's lines were written out */
		sweet_dcache_flush((vm_offset_t)s_pp.dva[k], len);
	}
'''),
    ('''	bool ok = lv_cam_develop(s_pp.raw, s_pp.dpa[k], s_pp.dpa[k] + at, s_pp.a, s_isp_m);
	sweet_dcache_flush((vm_offset_t)s_pp.dva[k], len);
	if (ok) {
		isp_darkfade(s_pp.dva[k], s_pp.dva[k] + at, s_pp.stride, s_pp.oh, true);
		sweet_dcache_flush((vm_offset_t)s_pp.dva[k], len);
	}
''', '''	const uint64_t a0 = mach_absolute_time();
	bool ok = lv_cam_develop(s_pp.raw, s_pp.dpa[k], s_pp.dpa[k] + at, s_pp.a, s_isp_m);
	const uint64_t a1 = mach_absolute_time();
	sweet_dcache_flush((vm_offset_t)s_pp.dva[k], len);
	if (ok) {
		isp_darkfade(s_pp.dva[k], s_pp.dva[k] + at, s_pp.stride, s_pp.oh, true);
		sweet_dcache_flush((vm_offset_t)s_pp.dva[k], len);
	}
	s_pp.a1_sum += a1 - a0;
	s_pp.a2_sum += mach_absolute_time() - a1;
'''),
    ('''		LOG("pano pipe (60 frames): develop %llu, noise reduction + enlargement %llu (both beside), the tick waited %llu us a frame",
		    us[0] / 60000, us[1] / 60000, us[2] / 60000);
		s_pp.a_sum = s_pp.b_sum = s_pp.w_sum = 0;
''', '''		LOG("pano pipe (60 frames): develop %llu, noise reduction + enlargement %llu (both beside), the tick waited %llu us a frame",
		    us[0] / 60000, us[1] / 60000, us[2] / 60000);
		{
			uint64_t p[6];
			absolutetime_to_nanoseconds(s_pp.a1_sum, &p[0]);
			absolutetime_to_nanoseconds(s_pp.a2_sum, &p[1]);
			absolutetime_to_nanoseconds(s_pp.q_sum, &p[2]);
			absolutetime_to_nanoseconds(s_pp.c_sum, &p[3]);
			absolutetime_to_nanoseconds(s_pp.f_sum, &p[4]);
			absolutetime_to_nanoseconds(s_pp.w_sum2, &p[5]);
			LOG("pano pipe parts: develop %llu + flushes and dark fade %llu; wait for the CPP %llu, noise reduction %llu, "
			    "enlargement %llu, its flush %llu us a frame", p[0] / 60000, p[1] / 60000, p[2] / 60000, p[3] / 60000,
			    p[4] / 60000, p[5] / 60000);
			s_pp.a1_sum = s_pp.a2_sum = s_pp.q_sum = s_pp.c_sum = s_pp.f_sum = s_pp.w_sum2 = 0;
		}
		s_pp.a_sum = s_pp.b_sum = s_pp.w_sum = 0;
'''),
])
patch('iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''		if (sb != NULL && db != NULL) {
			if (cva != NULL) {
				s.va = cva;                             /* (the camera's frames come from the pool) */
			} else {
				memcpy(sb, s.va, s.s->allocSize);
				s.va = sb;
			}
''', '''		/*
		 * lavender (mk_panofast.py): a source that is ordinary cached kernel memory (not the pool's, not write-combined:
		 * Panorama's 18 MB frames) is read where it is: the copy of all of it was 16 ms a transfer
		 */
		static int srcin = -1;
		if (srcin < 0) {
			uint32_t v = 7;
			PE_parse_boot_argn("lv_pano_fast", &v, sizeof(v));
			srcin = (v & 4) != 0;
		}
		const bool sin = srcin != 0 && cva == NULL && !s.s->gpuPool && s.s->scanoutPhys == 0 && !s.s->wrapped &&
		    s.s->arenaChunk < 0 && s.s->mapCache == kIOMapDefaultCache && d.s != s.s &&
		    OSDynamicCast(IOBufferMemoryDescriptor, s.s->memory) != NULL;
		if (sb != NULL && db != NULL) {
			if (cva != NULL) {
				s.va = cva;                             /* (the camera's frames come from the pool) */
			} else if (!sin) {
				memcpy(sb, s.va, s.s->allocSize);
				s.va = sb;
			}
'''),
    ('''		    dx == 0 && dy == 0 && dw == d.w && dh == d.h && (s.va == sb || s.va == cva);''',
     '''		    dx == 0 && dy == 0 && dw == d.w && dh == d.h && (s.va == sb || s.va == cva || sin);'''),
])
print('ok')
