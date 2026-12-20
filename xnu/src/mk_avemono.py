"""lavender: the encoder takes pictures that have brightness only.

A portrait photo carries its depth map and its mattes as monochrome HEVC pictures ('L008', one plane). The encoder service took only two
planes and left such a frame out; the whole photo was lost (-17102). Venus has no monochrome profile: the colour planes are a steady 128,
the brightness that iOS reads back is the same."""
import sys
p = sys.argv[1] + '/iokit/Kernel/arm/LavenderAve.cpp'
s = open(p, newline='').read()
def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:90])
    s = s.replace(a, b)
sub('''	bool window, key;
	uint64_t t1;

	IOLockLock(fSubmit);
''', '''	bool window, key, mono;
	uint64_t t1;

	IOLockLock(fSubmit);
''')
sub('''	if (in == NULL || in->planeCount < 2 || (f != 0x34323066 && f != 0x34323076)) {         /* '420f' '420v' */
''', '''	mono = in != NULL && f == 0x4c303038 && in->planeCount < 2;                             /* 'L008' (mk_avemono.py) */
	if (in == NULL || (!mono && (in->planeCount < 2 || (f != 0x34323066 && f != 0x34323076)))) {    /* '420f' '420v' */
''')
a = s.index('	p0 = &in->planes[0];\n	p1 = &in->planes[1];\n')
b = s.index('	/*\n	 * the coded buffer of this frame: the next one that no frame of ours is using', a)
body = s[a:b]
s = s[:a] + '''	if (mono) {                             /* lavender (mk_avemono.py) */
		const uint32_t need = fW * fH + fW * ((fH + 1) / 2);
		const uint32_t off = in->planeCount != 0 ? in->planes[0].offset : in->offset;
		const uint32_t bpr = in->planeCount != 0 ? in->planes[0].bytesPerRow : in->bytesPerRow;
		sw = in->width;
		sh = in->height;
		base = ave_view(in, &how);
		if (base == NULL || sw == 0 || sh == 0 || bpr < sw || (uint64_t)off + (uint64_t)(sh - 1) * bpr + sw > in->allocSize) {
			LOG("client %u frame %u: brightness-only surface %u: %ux%u, %u a row at %u of %u bytes: refused", fClient, fno, id,
			    sw, sh, bpr, off, in->allocSize);
			r = kIOReturnBadArgument;
			goto out;
		}
		if (fPad != NULL && fPadSize < need) {
			IOFreeData(fPad, fPadSize);
			fPad = NULL;
		}
		if (fPad == NULL) {
			fPad = (uint8_t *)IOMallocData(need);
			fPadSize = fPad != NULL ? need : 0;
		}
		if (fPad == NULL) {
			r = kIOReturnNoMemory;
			goto out;
		}
		const uint32_t n = MIN(sw, fW);
		ave_fresh(base + off, bpr, MIN(sh, fH), n);
		for (uint32_t i = 0; i < fH; i++) {
			const uint8_t *from = base + off + (size_t)MIN(i, sh - 1) * bpr;
			memcpy(fPad + (size_t)i * fW, from, n);
			memset(fPad + (size_t)i * fW + n, from[n - 1], fW - n);
		}
		memset(fPad + (size_t)fW * fH, 128, (size_t)fW * ((fH + 1) / 2));
		y = fPad;
		uv = fPad + fW * fH;
		ybpr = uvbpr = fW;
		tx = ty = 0;
		window = false;
		path = "brightness only";
	} else {
''' + ''.join(('\t' + l if l.strip() else l) for l in body.splitlines(True)).rstrip() + '\n	}\n' + s[b:]
open(p, 'w', newline='\n').write(s)
print('mk_avemono: ok')
