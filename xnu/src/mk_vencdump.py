"""lavender DIAG: the first camera recording's HEVC stream and one of its input pictures to the host (patch 1467 DIAG).

lv_venc_dump=1: the first encoder client at 1280 wide or more keeps its access units (parameter sets included,
Annex B, up to 12 MB) and its input picture number lv_venc_dump_frame (default 30, NV12 rows without padding).
lv:encdump 0 sends the stream, lv:encdump 1 the picture, like lv:camraw's frame (tools/steps.py "blob").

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
static uint8_t *
vd_alloc(uint32_t size, uint64_t *pa)   /* physically contiguous (the modem pool is too small) */
{
	IOBufferMemoryDescriptor *b = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
	    kIODirectionInOut | kIOMemoryPhysicallyContiguous, size, 4096);
	if (b == NULL) {
		return NULL;
	}
	*pa = b->getPhysicalSegment(0, NULL, kIOMemoryMapperNone);
	bzero(b->getBytesNoCopy(), size);
	return (uint8_t *)b->getBytesNoCopy();  /* kept for good */
}
extern "C" void lv_usb_shot_raw(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);
#define VD_BITS (8u << 20)
#define VD_PIC  (4u << 20)
static uint8_t *s_vd_bits, *s_vd_pic;
static uint64_t s_vd_bits_pa, s_vd_pic_pa;
static volatile uint32_t s_vd_len;
static uint32_t s_vd_on, s_vd_frame = 30, s_vd_w, s_vd_h, s_vd_n, s_vd_au;
static void *s_vd_uc;

extern "C" void
lv_venc_dump_cmd(const char *arg)
{
	bool pic = arg != NULL && strchr(arg, '1') != NULL;
	printf("LV AVE DUMP: %s: stream %u bytes in %u access units, picture %ux%u\\n", pic ? "picture" : "stream",
	    s_vd_len, s_vd_au, s_vd_w, s_vd_h);
	if (pic && s_vd_pic != NULL && s_vd_w != 0) {
		sweet_dcache_flush((vm_offset_t)s_vd_pic, VD_PIC);
		lv_usb_shot_raw(s_vd_pic_pa, s_vd_w, s_vd_h * 3 / 2, s_vd_w);
	} else if (!pic && s_vd_bits != NULL && s_vd_len != 0) {
		sweet_dcache_flush((vm_offset_t)s_vd_bits, VD_BITS);
		lv_usb_shot_raw(s_vd_bits_pa, s_vd_len, 1, s_vd_len);
	}
}

/* Venus's completion: its pump thread, its lock held, no lv_venc_* call from here */
static void
ave_done(void *ctx, uint32_t kind, const uint8_t *bits, uint32_t len, __unused uint64_t pts)
{
	struct ave_fly *f = (struct ave_fly *)ctx;
	if (s_vd_uc != NULL && (void *)f->uc == s_vd_uc && bits != NULL && len != 0 && s_vd_len + len <= VD_BITS) {
		memcpy(s_vd_bits + s_vd_len, bits, len);        /* (mk_vencdump.py) */
		s_vd_len += len;
		s_vd_au++;
	}
''')

sub('''	r = lv_venc_frame(fEnc, y, ybpr, uv, uvbpr, pts, key, ave_done, fl);''', '''	/* lavender DIAG (mk_vencdump.py) the first recording's stream and one picture */
	if (s_vd_uc == NULL && fW >= 1280) {
		(void)PE_parse_boot_argn("lv_venc_dump", &s_vd_on, sizeof(s_vd_on));
		(void)PE_parse_boot_argn("lv_venc_dump_frame", &s_vd_frame, sizeof(s_vd_frame));
		if (s_vd_on != 0 && s_vd_bits == NULL) {
			s_vd_bits = (uint8_t *)vd_alloc(VD_BITS, &s_vd_bits_pa);
			s_vd_pic = (uint8_t *)vd_alloc(VD_PIC, &s_vd_pic_pa);
		}
		if (s_vd_on != 0) {
			IOLog("LV AVE DUMP: buffers %s\\n", s_vd_bits != NULL && s_vd_pic != NULL ? "ok" : "NOT allocated");
		}
		if (s_vd_on != 0 && s_vd_bits != NULL && s_vd_pic != NULL) {
			s_vd_uc = this;
			s_vd_n = 0;
			IOLog("LV AVE DUMP: client %u %ux%u is kept\\n", fClient, fW, fH);
		}
	}
	if (s_vd_uc == this && s_vd_n++ == s_vd_frame && (uint64_t)fW * fH * 3 / 2 <= VD_PIC) {
		for (uint32_t r2 = 0; r2 < fH; r2++) {
			memcpy(s_vd_pic + (size_t)r2 * fW, y + (size_t)r2 * ybpr, fW);
		}
		for (uint32_t r2 = 0; r2 < fH / 2; r2++) {
			memcpy(s_vd_pic + (size_t)fW * fH + (size_t)r2 * fW, uv + (size_t)r2 * uvbpr, fW);
		}
		s_vd_w = fW;
		s_vd_h = fH;
		IOLog("LV AVE DUMP: picture %u kept\\n", s_vd_frame);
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
