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
