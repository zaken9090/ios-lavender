"""lavender: the video preview's picture without the trip to P3 and back, and without the packed copy nobody reads.

VideoToolbox asks the scaler for the preview as packed 10-bit P3 ('p420'); the display shows the 8-bit picture of the ring in
its place (mk_m2sp420.py). For each frame the CPU took the turned picture from BT.709 to P3, the MDP's matrix took it back,
and the packed surface was written as well: half of the transfer (profile of a Slo-mo recording, a third of a Gold core).
Now the 8-bit picture stays BT.709 and says so, and the packed surface is written (P3, through a row buffer) only while the
display holds no picture of the ring, that is when somebody else may be reading it. lv_m2s_lazy=0: always packed.
A destination that a transfer covers whole is no longer taken out of the caches before it is written.

usage: python mk_m2slazy.py XNU_TREE (after mk_isplean.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


M = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
S = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'

patch(S, '''/* lavender: a device wrote the pixels (Venus,''', '''/* lavender (mk_m2slazy.py): the pixels have BT.709's primaries */
void
sweet_surface_709(SweetSurface *s)
{
	if (s->state != NULL) {
		((uint8_t *)s->state->getBytesNoCopy())[SWEET_SURFACE_STATE_BULK + 0x3b] = 1;
	}
}

/* lavender: a device wrote the pixels (Venus,''')
patch(f'{tree}/iokit/Kernel/arm/SweetSurface.h', '''void sweet_surface_tags(SweetSurface *to, SweetSurface *from);
''', '''void sweet_surface_tags(SweetSurface *to, SweetSurface *from);
void sweet_surface_709(SweetSurface *s);        /* (mk_m2slazy.py) */
''')
patch(M, '''	sweet_surface_tags(t, p);               /* lavender (mk_fbmatrix.py) */
''', '''	sweet_surface_tags(t, p);               /* lavender (mk_fbmatrix.py) */
	sweet_surface_709(t);                   /* (mk_m2slazy.py) */
''')
patch(M, '''	for (uint32_t cy = 0; cy < d->h / 2; cy++) {
		uint8_t *c = d->va + cp->offset + (uint64_t)cy * cp->bytesPerRow;
		uint8_t *y0 = d->va + yp->offset + (uint64_t)(2 * cy) * yp->bytesPerRow, *y1 = y0 + yp->bytesPerRow;
		if (p3) {
''', '''	static uint8_t line[3][4096];           /* (mk_m2slazy.py) a row pair, the picture itself stays as it is; s_m2s_lock held */
	for (uint32_t cy = 0; fits && d->w <= sizeof(line[0]) && cy < d->h / 2; cy++) {
		uint8_t *c = d->va + cp->offset + (uint64_t)cy * cp->bytesPerRow;
		uint8_t *y0 = d->va + yp->offset + (uint64_t)(2 * cy) * yp->bytesPerRow, *y1 = y0 + yp->bytesPerRow;
		if (p3) {
			memcpy(line[0], y0, d->w);
			memcpy(line[1], y1, d->w);
			memcpy(line[2], c, d->w);
			y0 = line[0];
			y1 = line[1];
			c = line[2];
''')
patch(M, '''			m2s_p3_pack(pk, &d, p3 != 0);
''', '''			static int lazy = -1;           /* (mk_m2slazy.py) */
			static uint32_t packed, left;
			if (lazy < 0) {
				lazy = 1;
				PE_parse_boot_argn("lv_m2s_lazy", &lazy, sizeof(lazy));
			}
			bool shown = false;
			for (int i = 0; lazy != 0 && i < M2S_RING; i++) {
				shown = shown || (s_ring[i] != NULL && s_ring[i] != d.s && (lv_fb_holds(s_ring[i]) & 7) != 0);
			}
			if (shown) {
				left++;
				sweet_surface_touch(pk);
			} else {
				packed++;
				m2s_p3_pack(pk, &d, p3 != 0);
			}
			if ((packed + left) % 600 == 0) {
				IOLog("LV M2S: packed copies: %u written, %u left out (the display shows the 8-bit picture)\\n", packed, left);
			}
''')
patch(M, '''				sweet_dcache_flush((vm_offset_t)tv, d.s->allocSize);    /* no stale lines over what is kept */
				dva = tv;
''', '''				if (dx != 0 || dy != 0 || dw != d.w || dh != d.h) {     /* (mk_m2slazy.py) */
					sweet_dcache_flush((vm_offset_t)tv, d.s->allocSize);    /* no stale lines over what is kept */
				}
				dva = tv;
''')
print("ok")
