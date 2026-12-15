"""lavender DIAG: the first camera recording's HEVC stream and one of its input pictures to the host (patch 1467 DIAG).

lv_venc_dump=1: the first encoder client at 1280 wide or more keeps its access units (parameter sets included,
Annex B, up to 8 MB) and its input picture number lv_venc_dump_frame (default 30, NV12 rows without padding),
in physically contiguous 1 MB chunks (bigger contiguous blocks are not to be had after boot).
lv:encdump B K sends stream chunk K, lv:encdump P K picture chunk K, like lv:camraw's frame (tools/steps.py "blob").

usage: python mk_vencdump.py XNU_TREE
"""
import sys

t = sys.argv[1]
p = f'{t}/iokit/Kernel/arm/LavenderAve.cpp'
s = open(p, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''/* Venus's completion: its pump thread, its lock held, no lv_venc_* call from here */
static void
ave_done(void *ctx, uint32_t kind, const uint8_t *bits, uint32_t len, __unused uint64_t pts)
{
	struct ave_fly *f = (struct ave_fly *)ctx;
''', '''/* lavender DIAG (mk_vencdump.py) */
extern "C" void lv_usb_shot_raw(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);
#define VD_CH   (1u << 20)
#define VD_NB   8u
#define VD_NP   4u
struct vd_store {
	uint8_t *va[VD_NB];
	uint64_t pa[VD_NB];
	uint32_t n, len;
};
static struct vd_store s_vd_b, s_vd_p;
static uint32_t s_vd_on, s_vd_frame = 30, s_vd_w, s_vd_h, s_vd_n, s_vd_au, s_vd_tried;
static void *s_vd_uc;

static void
vd_alloc(struct vd_store *d, uint32_t n)
{
	for (d->n = 0; d->n < n; d->n++) {
		IOBufferMemoryDescriptor *b = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
		    kIODirectionInOut | kIOMemoryPhysicallyContiguous, VD_CH, 4096);
		if (b == NULL) {
			break;
		}
		d->va[d->n] = (uint8_t *)b->getBytesNoCopy();  /* kept for good */
		d->pa[d->n] = b->getPhysicalSegment(0, NULL, kIOMemoryMapperNone);
	}
}

static void
vd_put(struct vd_store *d, const uint8_t *src, uint32_t len)
{
	while (len != 0 && d->len < d->n * VD_CH) {
		uint32_t c = d->len / VD_CH, o = d->len % VD_CH, k = MIN(len, VD_CH - o);
		memcpy(d->va[c] + o, src, k);
		d->len += k;
		src += k;
		len -= k;
	}
}

extern "C" void
lv_venc_dump_cmd(const char *arg)
{
	while (*arg == ' ') {
		arg++;
	}
	struct vd_store *d = *arg == 'P' ? &s_vd_p : &s_vd_b;
	uint32_t k = arg[0] != 0 && arg[1] == ' ' ? (uint32_t)(arg[2] - '0') : 0;
	uint32_t len = k < d->n && d->len > k * VD_CH ? MIN(d->len - k * VD_CH, VD_CH) : 0;
	printf("LV AVE DUMP: %c chunk %u: %u bytes (stream %u bytes in %u access units, picture %ux%u, %u+%u chunks)\\n",
	    *arg == 'P' ? 'P' : 'B', k, len, s_vd_b.len, s_vd_au, s_vd_w, s_vd_h, s_vd_b.n, s_vd_p.n);
	if (len != 0) {
		sweet_dcache_flush((vm_offset_t)d->va[k], VD_CH);
		lv_usb_shot_raw(d->pa[k], len, 1, len);
	}
}

/* Venus's completion: its pump thread, its lock held, no lv_venc_* call from here */
static void
ave_done(void *ctx, uint32_t kind, const uint8_t *bits, uint32_t len, __unused uint64_t pts)
{
	struct ave_fly *f = (struct ave_fly *)ctx;
	if (s_vd_uc != NULL && (void *)f->uc == s_vd_uc && bits != NULL && len != 0) {
		vd_put(&s_vd_b, bits, len);             /* (mk_vencdump.py) */
		s_vd_au++;
	}
''')

sub('''	r = lv_venc_frame(fEnc, y, ybpr, uv, uvbpr, pts, key, ave_done, fl);''', '''	/* lavender DIAG (mk_vencdump.py) the first recording's stream and one picture */
	if (s_vd_uc == NULL && !s_vd_tried && fW >= 1280) {
		s_vd_tried = 1;
		(void)PE_parse_boot_argn("lv_venc_dump", &s_vd_on, sizeof(s_vd_on));
		(void)PE_parse_boot_argn("lv_venc_dump_frame", &s_vd_frame, sizeof(s_vd_frame));
		if (s_vd_on != 0) {
			vd_alloc(&s_vd_b, VD_NB);
			vd_alloc(&s_vd_p, VD_NP);
			s_vd_uc = this;
			s_vd_n = 0;
			IOLog("LV AVE DUMP: client %u %ux%u is kept, %u + %u chunks\\n", fClient, fW, fH, s_vd_b.n, s_vd_p.n);
		}
	}
	if (s_vd_uc == this && s_vd_n++ == s_vd_frame) {
		for (uint32_t r2 = 0; r2 < fH; r2++) {
			vd_put(&s_vd_p, y + (size_t)r2 * ybpr, fW);
		}
		for (uint32_t r2 = 0; r2 < fH / 2; r2++) {
			vd_put(&s_vd_p, uv + (size_t)r2 * uvbpr, fW);
		}
		s_vd_w = fW;
		s_vd_h = fH;
		IOLog("LV AVE DUMP: picture %u kept (%u bytes)\\n", s_vd_frame, s_vd_p.len);
	}
	r = lv_venc_frame(fEnc, y, ybpr, uv, uvbpr, pts, key, ave_done, fl);''')
open(p, 'w', newline='\n').write(s)

p = f'{t}/bsd/dev/sweet_usb.c'
s = open(p, newline='').read()
sub('''	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''', '''	} else if (strncmp(cmd, "lv:encdump", 10) == 0) {
		extern void lv_venc_dump_cmd(const char *arg);  /* lavender DIAG (mk_vencdump.py) */
		lv_venc_dump_cmd(cmd + 10);
	} else if (strncmp(cmd, "lv:camraw", 9) == 0) {''')
open(p, 'w', newline='\n').write(s)
print('mk_vencdump: ok')
