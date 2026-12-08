"""lavender: Venus video codec, stage 3b - AppleD5500 on Venus (patch 1325, on top of 1324).

docs/VIDEO-PLAN.md step 3. iOS's H264H8.videodecoder (VideoToolbox's hardware H.264/HEVC decoder on the
iPhone X) talks to the kext AppleD5500 through IOServiceOpen(type 1) and 7 struct selectors. The kext never
loads here (it matches /arm-io/vxd, which the lavender ADT does not have), so xnu publishes a service of that
name and answers the same ABI with Venus sessions:

  sel 7  async port: decoded frames come back as {frame#, status, slot} messages
  sel 3  map {index, IOSurface id}: 0x80 is the bitstream ring (AVCC samples + 63 response records of 0x410
         bytes at offset S), 0..N-1 the decoder's output pool. Pool surfaces are mapped into the Venus IOMMU
         window (stage 3a) and Venus writes them in place when their planes have Venus' NV12 layout (stride
         128-aligned, luma lines 32-aligned, chroma right after), else into a private buffer copied over.
  sel 0  create: SESSION_INIT, frame size, NV12, dynamic output buffers, decode output order (VideoToolbox
         reorders), buffer requirements, internal buffers, LOAD_RESOURCES, START, then the parameter sets
         (the blob at ring offset 0) as CODECCONFIG. Answers the DPB size (pool = Venus' output count) and
         the coded size in 16-pixel units (the pixel buffers' extended pixels = Venus' padding).
  sel 2  decode: the AVCC sample is converted to Annex B into a bounce input buffer, the frame's pool buffer
         is queued (FTB), ETB with the frame number as tag. FBD -> response record (picture's pool index,
         ring offset and length to free, release list) -> async message. Venus' READONLY outputs stay
         references until its RELEASE_BUFFER_REFERENCE event puts them on the next release list.
  sel 1  destroy: STOP, RELEASE_RESOURCES, SESSION_END; the reply lists every pool buffer still owed.
  sel 4  unmap, sel 5 crypt: not supported (FairPlay content stays on the software path).

A pump thread drains the Venus message queue (1 ms while a session lives, 1 s otherwise; the IRQ comes
later) under one lock with the command queue; selectors that wait for an answer sleep on that lock.
The IOMMU window now has an allocator (1 MB granules, unmap with TLB flush) so sessions can come and go.

Only 4:2:0 8-bit streams: H.264 profiles 66/77/88/100, HEVC Main / Main Still; others are refused at sel 0
and VideoToolbox stays on its software decoders.

boot-args: lv_venus=7 (service on; lv_venus_iommu defaults to 1 there, the firmware log to errors only and
no test decode unless lv_venus_codec is given), lv_d5_hevc (default 1: advertise HEVCSupported),
lv_d5_direct (default 1: write pool surfaces in place when the layout fits; 0: always the private copy),
lv_d5_log (default 8: frames logged per session).

usage: python mk_venus4.py XNU_TREE
"""
import sys

tree = sys.argv[1]
VENUS = f'{tree}/iokit/Kernel/arm/LavenderVenus.cpp'


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


# ---------------------------------------------------------------- SweetSurface: a device wrote the pixels
# va2: GL keeps texture copies of IOSurfaces by (id, seed); Venus' writes left the seed alone, so recycled pool
# buffers showed old frames in bands. A decoded frame moves the seed as a CPU unlock after a write does.
SURF = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
SURFH = f'{tree}/iokit/Kernel/arm/SweetSurface.h'
patch(SURF, '''static uint32_t *
sweet_surface_seed(SweetSurface *s)
{
	return (uint32_t *)((uint8_t *)s->state->getBytesNoCopy() + SWEET_SURFACE_STATE_SEED);
}
''', '''static uint32_t *
sweet_surface_seed(SweetSurface *s)
{
	return (uint32_t *)((uint8_t *)s->state->getBytesNoCopy() + SWEET_SURFACE_STATE_SEED);
}

/* lavender: a device wrote the pixels (Venus, xnu/src/mk_venus4.py): a new seed, as an unlock after a write */
void
sweet_surface_touch(SweetSurface *s)
{
	if (s != NULL && s->state != NULL) {
		(void)OSIncrementAtomic((volatile SInt32 *)sweet_surface_seed(s));
	}
}
''')
patch(SURFH, '''SweetSurface *sweet_surface_copy(uint32_t id);
''', '''SweetSurface *sweet_surface_copy(uint32_t id);

/* A device wrote the pixels: move the seed (mk_venus4.py). */
void sweet_surface_touch(SweetSurface *s);
''')

# ---------------------------------------------------------------- includes, level
patch(VENUS, '#include <IOKit/IOLocks.h>\n',
      '#include <IOKit/IOLocks.h>\n#include <IOKit/IOService.h>\n#include <IOKit/IOPlatformExpert.h>\n#include <IOKit/IOUserClient.h>\n'
      '#include <IOKit/IOKitKeys.h>\n#include <sys/proc.h>\n#include "SweetSurface.h"\n')
patch(VENUS, 'static uint64_t t0;\n', 'static uint64_t t0;\nstatic uint32_t s_level;    /* lv_venus */\n')
patch(VENUS, '''	uint32_t level = (uint32_t)(uintptr_t)arg;
	t0 = mach_absolute_time();''', '''	uint32_t level = (uint32_t)(uintptr_t)arg;
	s_level = level;
	t0 = mach_absolute_time();''')
patch(VENUS, '''	uint32_t iommu = 0;
	PE_parse_boot_argn("lv_venus_iommu",''', '''	uint32_t iommu = s_level >= 7 ? 1 : 0;      /* AppleD5500 maps IOSurfaces (mk_venus4.py) */
	PE_parse_boot_argn("lv_venus_iommu",''')
patch(VENUS, '	uint32_t dbg = 0x3f;\n', '	uint32_t dbg = s_level >= 7 ? 0x18 : 0x3f;     /* level 7: errors and fatal only */\n')

# ---------------------------------------------------------------- IOVA allocator
patch(VENUS, 'static uint32_t s_cbp, s_iova_next = IOVA_WIN;\n',
      'static uint32_t s_cbp;\nstatic uint8_t s_gran[1024];             /* window granules of 1 MB in use (mk_venus4.py) */\n'
      'static uint64_t s_dummy_pa;              /* a spare page: pads mappings up to the size Venus wants */\n')
OLDMAP_HEAD = '''/* map size bytes of md at a fresh window IOVA (one guard page after); 0 on failure */
static uint32_t
iommu_map_md(IOMemoryDescriptor *md, uint32_t size)
{
	size = (size + 4095) & ~4095u;
	IOLockLock(s_iommu_lock);
	uint32_t iova = s_iova_next;
	if ((uint64_t)iova + size + 4096 > 0x100000000ull) {
		IOLockUnlock(s_iommu_lock);
		return 0;
	}
	for (uint32_t off = 0; off < size; off += 4096) {
		uint64_t len = 0, pa = md->getPhysicalSegment(off, &len, kIOMemoryMapperNone);
		uint32_t v = iova + off, i2 = (v - IOVA_WIN) >> 21, i3 = (v >> 12) & 511;
		if (pa == 0) {
			IOLockUnlock(s_iommu_lock);
			return 0;
		}
		if (pt_l3[i2] == NULL) {
			uint64_t l3_pa = 0;
			pt_l3[i2] = pt_page(&l3_pa);
			if (pt_l3[i2] == NULL) {
				IOLockUnlock(s_iommu_lock);
				return 0;
			}
			pt_l2[i2] = l3_pa | PTE_TABLE;
		}
		pt_l3[i2][i3] = (pa & ~0xfffull) | PTE_AF | PTE_AP_RW | PTE_ATTR_NC | PTE_PAGE;
	}
	s_iova_next = iova + size + 4096;
	iommu_tlb_flush();
	IOLockUnlock(s_iommu_lock);
	return iova;
}
'''
NEWMAP = '''/* clear the window PTEs of [iova, iova + total) and give its granules back */
static void
iommu_unmap(uint32_t iova, uint32_t total)
{
	if (iova < IOVA_WIN || total == 0) {
		return;
	}
	IOLockLock(s_iommu_lock);
	uint32_t span = (total + 4096 + 0xfffff) & ~0xfffffu;  /* as iommu_map: a guard page, whole granules */
	for (uint32_t off = 0; off < span; off += 4096) {
		uint32_t v = iova + off, i2 = (v - IOVA_WIN) >> 21, i3 = (v >> 12) & 511;
		if (pt_l3[i2] != NULL) {
			pt_l3[i2][i3] = 0;
		}
	}
	iommu_tlb_flush();
	for (uint32_t g = (iova - IOVA_WIN) >> 20, n = 0; n < span >> 20 && g < 1024; g++, n++) {
		s_gran[g] = 0;
	}
	IOLockUnlock(s_iommu_lock);
}

/*
 * map size bytes of md at a free window IOVA, then the spare page up to total (Venus may want more than the
 * surface holds); a guard page after, whole 1 MB granules. 0 on failure.
 */
static uint32_t
iommu_map(IOMemoryDescriptor *md, uint32_t size, uint32_t total)
{
	size = (size + 4095) & ~4095u;
	total = MAX((total + 4095) & ~4095u, size);
	uint32_t span = (total + 4096 + 0xfffff) & ~0xfffffu, ng = span >> 20, g0 = 0, run = 0;
	IOLockLock(s_iommu_lock);
	if (s_dummy_pa == 0) {
		(void)pt_page(&s_dummy_pa);
	}
	for (uint32_t g = 0; g < 1024 && run < ng; g++) {
		run = s_gran[g] ? 0 : run + 1;
		g0 = run == 1 ? g : g0;
	}
	if (run < ng || ng == 0 || s_dummy_pa == 0) {
		IOLockUnlock(s_iommu_lock);
		LOG("IOMMU: no window space for %#x bytes", total);
		return 0;
	}
	uint32_t iova = IOVA_WIN + (g0 << 20);
	bool ok = true;
	for (uint32_t off = 0; off < total && ok; off += 4096) {
		uint64_t len = 0, pa = off < size ? md->getPhysicalSegment(off, &len, kIOMemoryMapperNone) : s_dummy_pa;
		uint32_t v = iova + off, i2 = (v - IOVA_WIN) >> 21, i3 = (v >> 12) & 511;
		if (pa == 0) {
			ok = false;
			break;
		}
		if (pt_l3[i2] == NULL) {
			uint64_t l3_pa = 0;
			pt_l3[i2] = pt_page(&l3_pa);
			if (pt_l3[i2] == NULL) {
				ok = false;
				break;
			}
			pt_l2[i2] = l3_pa | PTE_TABLE;
		}
		pt_l3[i2][i3] = (pa & ~0xfffull) | PTE_AF | PTE_AP_RW | PTE_ATTR_NC | PTE_PAGE;
	}
	for (uint32_t g = g0; g < g0 + ng; g++) {
		s_gran[g] = 1;
	}
	IOLockUnlock(s_iommu_lock);
	if (!ok) {
		iommu_unmap(iova, total);
		return 0;
	}
	IOLockLock(s_iommu_lock);
	iommu_tlb_flush();
	IOLockUnlock(s_iommu_lock);
	return iova;
}

/* the stage-2 test decode's mapping */
static uint32_t
iommu_map_md(IOMemoryDescriptor *md, uint32_t size)
{
	return iommu_map(md, size, size);
}
'''
patch(VENUS, OLDMAP_HEAD, NEWMAP)

# ---------------------------------------------------------------- drain: D5500 sessions
patch(VENUS, '''		if (dw > 2 && pkt[2] == 0x4c560001u && sess_msg(pkt, dw)) {
			continue;                       /* our test session (stage 2) */
		}''', '''		if (dw > 2 && pkt[2] == 0x4c560001u && sess_msg(pkt, dw)) {
			continue;                       /* our test session (stage 2) */
		}
		if (dw > 2 && (pkt[2] & ~0xfu) == 0x4c560100u && d5_msg(pkt, dw)) {
			continue;                       /* an AppleD5500 session (mk_venus4.py) */
		}''')
patch(VENUS, 'static bool sess_msg(const uint32_t *p, uint32_t dw);\n',
      'static bool sess_msg(const uint32_t *p, uint32_t dw);\nstatic bool d5_msg(const uint32_t *p, uint32_t dw);\n')

# ---------------------------------------------------------------- the service
D5 = r'''/* ---------------------------------------------------------------- stage 3b: AppleD5500 on Venus (mk_venus4.py) */

#define D5_SID0             0x4c560100u         /* session cookies D5_SID0 + slot */
#define D5_MAXS             6
#define D5_POOL             32                  /* output pool indexes 0..31 */
#define D5_BITSTREAM        0x80
#define D5_NIN              8                   /* bounce input buffers */
#define D5_NINT             12                  /* internal buffers */
#define D5_TAGS             64                  /* frames in flight, by frame# % 64 */
#define D5_RECS             63
#define D5_RECSZ            0x410
#define D5_NREL             60                  /* u16 release indexes between +0x08 and +0x80 */

struct d5buf {                                  /* kernel pages Venus sees through the window */
	IOBufferMemoryDescriptor *md;
	uint8_t *va;
	uint32_t iova, size;
};

struct d5pool {
	SweetSurface *surf;
	uint8_t *va;                            /* kernel address of the surface's pixels */
	uint32_t iova, map, yoff;               /* window address of the surface (map bytes), its luma offset */
	struct d5buf copy;                      /* Venus writes here when the layout differs */
	bool ready, direct, queued, held, owed; /* owed: the decoder still counts it in its DPB */
};

struct d5tag {
	uint32_t frame, ringoff, len, idx;
	uint64_t t;
	bool busy;
};

struct d5sess {
	bool used, live, dead;
	uint32_t sid, codec, w, h, nal, S;
	OSAsyncReference64 ref;
	bool hasref;
	SweetSurface *bs;                       /* bitstream ring */
	uint8_t *bsva;
	uint32_t bssize;
	struct d5pool pool[D5_POOL];
	struct d5buf in[D5_NIN], intl[D5_NINT];
	bool inbusy[D5_NIN];
	unsigned nin, nintl, npool;
	uint32_t ystride, ysc, uvsc, outsize, insize;
	struct d5tag tag[D5_TAGS];
	uint16_t rel[D5_NREL];
	unsigned nrel;
	uint32_t want, herr;
	bool hit;
	struct vreq req[12];
	unsigned nreq;
	unsigned frames, fbds, done, mism, errs, logged, copies;
	uint64_t dec_us;
	char who[24];
};

static struct d5sess d5s[D5_MAXS];
static IOLock *s_vlock;                         /* command queue, message drain, sessions */
static unsigned s_live;                         /* live sessions + waiters: pump polls at 1 ms */
static int s_pump_ev;
static uint32_t s_d5_direct = 1, s_d5_log = 8;

static void
d5_flush(const void *va, uint32_t n)
{
	if (va != NULL && n != 0) {
		sweet_dcache_flush((vm_offset_t)va, n);
	}
}

static bool
d5_alloc(struct d5buf *b, uint32_t size)
{
	size = (size + 4095) & ~4095u;
	b->md = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task, kIODirectionInOut, size, 4096);
	if (b->md == NULL) {
		return false;
	}
	b->va = (uint8_t *)b->md->getBytesNoCopy();
	b->size = size;
	bzero(b->va, size);
	d5_flush(b->va, size);
	b->iova = iommu_map(b->md, size, size);
	if (b->iova == 0) {
		OSSafeReleaseNULL(b->md);
		b->va = NULL;
		return false;
	}
	return true;
}

static void
d5_free(struct d5buf *b)
{
	if (b->iova != 0) {
		iommu_unmap(b->iova, b->size);
	}
	OSSafeReleaseNULL(b->md);
	b->va = NULL;
	b->iova = b->size = 0;
}

/* wait for the pump: lock held; false on timeout */
static bool
d5_wait(void *ev, bool *flag, unsigned msec)
{
	uint64_t dl;
	clock_interval_to_deadline(msec, kMillisecondScale, &dl);
	s_live++;
	IOLockWakeup(s_vlock, &s_pump_ev, false);
	while (!*flag) {
		if (IOLockSleepDeadline(s_vlock, ev, dl, THREAD_UNINT) == THREAD_TIMED_OUT) {
			break;
		}
	}
	s_live--;
	return *flag;
}

/* sleep once until the pump wakes ev or msec pass (lock held) */
static void
d5_nap(void *ev, unsigned msec)
{
	uint64_t dl;
	clock_interval_to_deadline(msec, kMillisecondScale, &dl);
	s_live++;
	IOLockWakeup(s_vlock, &s_pump_ev, false);
	(void)IOLockSleepDeadline(s_vlock, ev, dl, THREAD_UNINT);
	s_live--;
}

/* a command with an answer (lock held) */
static bool
d5_cmd(struct d5sess *s, const uint32_t *c, uint32_t want, const char *what)
{
	s->want = want;
	s->hit = false;
	s->herr = 0;
	if (!cmd_write(c)) {
		s->want = 0;
		return false;
	}
	bool got = d5_wait(&s->want, &s->hit, 2000);
	s->want = 0;
	if (!got || s->herr != 0) {
		LOG("t=%u D5 %s: %s %s (error %#x)", ms(), s->who, what, got ? "failed" : "NO ANSWER", s->herr);
		sfr_log();
		return false;
	}
	return true;
}

static void
d5_prop(struct d5sess *s, uint32_t ptype, uint32_t a, uint32_t b, uint32_t c, unsigned nargs)
{
	uint32_t p[8] = { 20 + 4 * nargs, 0x11001, s->sid, 1, ptype, a, b, c };
	cmd_write(p);
}

static const struct vreq *
d5_req(struct d5sess *s, uint32_t type)
{
	for (unsigned i = 0; i < s->nreq; i++) {
		if (s->req[i].type == type) {
			return &s->req[i];
		}
	}
	return NULL;
}

/* AVCC (big-endian nal-byte lengths) to Annex B; output length or 0 */
static uint32_t
d5_annexb(const uint8_t *src, uint32_t len, uint32_t nal, uint8_t *dst, uint32_t max)
{
	uint32_t i = 0, o = 0;
	while (i + nal <= len) {
		uint32_t n = 0;
		for (uint32_t k = 0; k < nal; k++) {
			n = (n << 8) | src[i + k];
		}
		i += nal;
		if (n == 0 || n > len - i || o + 4 + n > max) {
			return 0;
		}
		dst[o] = 0;
		dst[o + 1] = 0;
		dst[o + 2] = 0;
		dst[o + 3] = 1;
		memcpy(dst + o + 4, src + i, n);
		o += 4 + n;
		i += n;
	}
	return i == len ? o : 0;
}

/* the profile of the first SPS in an Annex-B blob: true if 4:2:0 8-bit */
static bool
d5_profile_ok(const struct d5sess *s, const uint8_t *b, uint32_t n, uint32_t *prof)
{
	for (uint32_t i = 0; i + 8 < n; i++) {
		if (b[i] != 0 || b[i + 1] != 0 || b[i + 2] != 1) {
			continue;
		}
		const uint8_t *h = b + i + 3;
		if (s->codec == 0x2 && (h[0] & 0x1f) == 7) {
			*prof = h[1];
			return h[1] == 66 || h[1] == 77 || h[1] == 88 || h[1] == 100;
		}
		if (s->codec == 0x2000 && ((h[0] >> 1) & 0x3f) == 33) {
			*prof = h[3] & 0x1f;            /* general_profile_idc after the 2-byte header and 1 byte of ids */
			return *prof == 1 || *prof == 3;
		}
	}
	*prof = 0;
	return true;                            /* no SPS in the blob: let Venus judge */
}

static int
d5_pool_of(struct d5sess *s, uint32_t iova)
{
	for (unsigned i = 0; i < D5_POOL; i++) {
		struct d5pool *p = &s->pool[i];
		if (p->ready && (p->direct ? p->iova + p->yoff : p->copy.iova) == iova) {
			return (int)i;
		}
	}
	return -1;
}

/* forget the Venus view of a pool surface (the surface stays) */
static void
d5_pool_unready(struct d5pool *p)
{
	if (p->iova != 0) {
		iommu_unmap(p->iova, p->map);
	}
	d5_free(&p->copy);
	p->iova = p->map = p->yoff = 0;
	p->va = NULL;
	p->ready = p->direct = p->queued = p->held = p->owed = false;
}

static void
d5_pool_drop(struct d5pool *p)
{
	if (p->iova != 0) {
		iommu_unmap(p->iova, p->map);
	}
	d5_free(&p->copy);
	OSSafeReleaseNULL(p->surf);
	bzero(p, sizeof(*p));
}

/* first use of a pool surface: map it (direct) or give it a private buffer */
static bool
d5_pool_ready(struct d5sess *s, unsigned idx)
{
	struct d5pool *p = &s->pool[idx];
	if (p->ready) {
		return true;
	}
	SweetSurface *f = p->surf;
	if (f == NULL || f->memory == NULL || s->outsize == 0) {
		return false;
	}
	p->va = (uint8_t *)f->kernelAddress();
	uint32_t y = f->planes[0].offset, uv = f->planes[1].offset;
	bool fits = f->planeCount == 2 && !f->wrapped && (y & 4095) == 0 && f->planes[0].bytesPerRow == s->ystride &&
	    f->planes[1].bytesPerRow == s->ystride && uv - y == s->ystride * s->ysc &&
	    f->allocSize >= uv + s->ystride * s->uvsc;
	if (idx == 0 || s->logged < 2) {
		LOG("D5 %s: pool %u = surface %u %ux%u '%c%c%c%c' planes %u: Y bpr %u off %u h %u, UV bpr %u off %u h %u, size %u;"
		    " Venus stride %u lines %u/%u: %s", s->who, idx, f->id, f->width, f->height, (f->pixelFormat >> 24) & 0xff,
		    (f->pixelFormat >> 16) & 0xff, (f->pixelFormat >> 8) & 0xff, f->pixelFormat & 0xff, f->planeCount,
		    f->planes[0].bytesPerRow, y, f->planes[0].height, f->planes[1].bytesPerRow, uv, f->planes[1].height,
		    f->allocSize, s->ystride, s->ysc, s->uvsc, fits && s_d5_direct ? "in place" : "private copy");
	}
	if (fits && s_d5_direct && p->va != NULL) {
		p->map = MAX(f->allocSize, y + s->outsize);
		p->iova = iommu_map(f->memory, MIN((uint32_t)f->memory->getLength(), f->allocSize), p->map);
		p->yoff = y;
		p->direct = p->iova != 0;
	}
	if (!p->direct && (p->va == NULL || !d5_alloc(&p->copy, s->outsize))) {
		LOG("D5 %s: pool %u: no mapping", s->who, idx);
		return false;
	}
	p->ready = true;
	return true;
}

/* Venus' NV12 into the surface's planes */
static void
d5_copy_out(struct d5sess *s, struct d5pool *p)
{
	SweetSurface *f = p->surf;
	d5_flush(p->copy.va, s->outsize);
	for (unsigned pl = 0; pl < 2 && pl < f->planeCount; pl++) {
		const struct sweet_surface_plane *q = &f->planes[pl];
		const uint8_t *src = p->copy.va + (pl ? s->ystride * s->ysc : 0);
		uint8_t *dst = p->va + q->offset;
		uint32_t rows = MIN(q->height, pl ? s->uvsc : s->ysc), bytes = MIN(q->bytesPerRow, s->ystride);
		for (uint32_t r = 0; r < rows; r++) {
			memcpy(dst + (uint64_t)r * q->bytesPerRow, src + (uint64_t)r * s->ystride, bytes);
		}
		d5_flush(dst, rows * q->bytesPerRow);
	}
	s->copies++;
}

static void
d5_release(struct d5sess *s, unsigned idx)
{
	if (s->nrel < D5_NREL) {
		s->rel[s->nrel++] = (uint16_t)idx;
	} else {
		LOG("D5 %s: release list full (pool %u)", s->who, idx);
	}
}

class AppleD5500UserClient;
static IOReturn d5_async(OSAsyncReference64 ref, io_user_reference_t *args, uint32_t n);

/* a frame's response record and async message (lock held) */
static void
d5_complete(struct d5sess *s, struct d5tag *t, uint32_t idx, uint32_t status)
{
	uint32_t slot = t->frame % D5_RECS;
	if (s->bsva != NULL && s->S != 0 && s->S + (slot + 1) * D5_RECSZ <= s->bssize) {
		uint8_t *r = s->bsva + s->S + slot * D5_RECSZ;
		bzero(r, D5_RECSZ);
		*(uint16_t *)(r + 0x06) = (uint16_t)s->nrel;
		for (unsigned i = 0; i < s->nrel; i++) {
			*(uint16_t *)(r + 0x08 + 2 * i) = s->rel[i];
			if (s->rel[i] < D5_POOL) {
				s->pool[s->rel[i]].owed = false;
			}
		}
		s->nrel = 0;
		*(uint32_t *)(r + 0x88) = 0;
		*(uint32_t *)(r + 0x94) = idx;
		*(uint32_t *)(r + 0x9c) = t->ringoff;
		*(uint32_t *)(r + 0xa0) = t->len;
		__asm__ volatile ("dsb sy" ::: "memory");
		d5_flush(r, D5_RECSZ);          /* the kernel view may be write-combined: drop the reader's stale lines */
	}
	t->busy = false;
	s->done++;
	if (s->hasref) {
		io_user_reference_t a[3] = { t->frame, status, slot };
		(void)d5_async(s->ref, a, 3);
	}
}

/* messages of the D5500 sessions (pump thread, lock held) */
static bool
d5_msg(const uint32_t *p, uint32_t dw)
{
	uint32_t k = p[2] - D5_SID0;
	if (k >= D5_MAXS || !d5s[k].used) {
		LOG("D5: message %#x for a gone session %#x", p[1], p[2]);
		return true;
	}
	struct d5sess *s = &d5s[k];
	switch (p[1]) {
	case 0x221007:                          /* EBD: error, offset, filled, input tag, buffer */
		for (unsigned i = 0; dw > 7 && i < s->nin; i++) {
			if (s->in[i].iova == p[7]) {
				s->inbusy[i] = false;
			}
		}
		if (p[3] != 0) {
			LOG("D5 %s: EBD error %#x (tag %u)", s->who, p[3], dw > 6 ? p[6] : 0);
			s->errs++;
		}
		IOLockWakeup(s_vlock, &s->inbusy, false);
		break;
	case 0x221008: {                        /* FBD (uncompressed plane 0) */
		if (dw < 24) {
			break;
		}
		uint32_t flags = p[8], filled = p[13], ftag = p[19];
		int idx = d5_pool_of(s, p[23]);
		s->fbds++;
		if (idx < 0) {
			LOG("D5 %s: FBD for an unknown buffer %#x", s->who, p[23]);
			break;
		}
		struct d5pool *b = &s->pool[idx];
		b->queued = false;
		b->held = (flags & 0x200) != 0;     /* READONLY: Venus keeps it as a reference */
		if (filled == 0) {
			if (!b->held) {
				d5_release(s, (unsigned)idx);
			}
			break;
		}
		struct d5tag *t = &s->tag[ftag % D5_TAGS];
		if (!t->busy || t->frame != ftag) {
			LOG("D5 %s: picture for frame %u with no frame waiting (buffer %d)", s->who, ftag, idx);
			if (!b->held) {
				d5_release(s, (unsigned)idx);
			}
			break;
		}
		/* earlier frames with no picture (Venus skipped them): no picture for them */
		for (uint32_t f = ftag - MIN(ftag, (uint32_t)D5_TAGS - 1); f < ftag; f++) {
			struct d5tag *e = &s->tag[f % D5_TAGS];
			if (e->busy && e->frame == f) {
				LOG("D5 %s: frame %u had no picture", s->who, f);
				s->errs++;
				d5_complete(s, e, e->idx, kIOReturnError);
			}
		}
		if (b->direct) {
			d5_flush(b->va + b->yoff, s->ystride * s->ysc + s->ystride * s->uvsc);
		} else {
			d5_copy_out(s, b);
		}
		sweet_surface_touch(b->surf);       /* GL's texture copies of it are stale now */
		if (!b->held) {
			d5_release(s, (unsigned)idx);
		}
		unsigned us = us_since(t->t);
		s->dec_us += us;
		if ((unsigned)idx != t->idx) {
			s->mism++;
		}
		if (s->fbds % 300 == 0) {
			LOG("t=%u D5 %s: %u frames in, %u done, %u errors, %u index mismatches, %u us per frame", ms(), s->who,
			    s->frames, s->done, s->errs, s->mism, (unsigned)(s->dec_us / s->fbds));
		}
		if (s->logged < s_d5_log || (p[5] != 0 && s->errs < 20)) {
			s->logged++;
			LOG("t=%u D5 %s: frame %u -> pool %d (queued with %u) flags %#x pic %#x error %#x, %u us", ms(), s->who,
			    ftag, idx, t->idx, flags, p[22], p[5], us);
		}
		if (p[5] != 0) {
			s->errs++;
		}
		d5_complete(s, t, (uint32_t)idx, 0);
		break;
	}
	case 0x221009:                          /* PROPERTY_INFO: buffer requirements */
		if (dw > 4 && p[4] == 0x202001) {
			s->nreq = 0;
			for (uint32_t i = 5; i + 8 <= dw && s->nreq < 12; i += 8) {
				memcpy(&s->req[s->nreq++], &p[i], sizeof(struct vreq));
			}
		}
		break;
	case 0x21001:                           /* EVENT: id, data 1, data 2, ext */
		if (p[3] == 0x1000006 && dw > 6) {  /* RELEASE_BUFFER_REFERENCE: packet buffer */
			int idx = d5_pool_of(s, p[6]);
			if (idx >= 0) {
				s->pool[idx].held = false;
				d5_release(s, (unsigned)idx);
			}
		} else if (p[3] == 0x1000003) {     /* SEQUENCE_CHANGED: the firmware waits for CONTINUE */
			LOG("t=%u D5 %s: sequence %s (ext %08x %08x %08x %08x): continue", ms(), s->who,
			    p[4] == 0x1000001 ? "fits" : "NEEDS MORE BUFFERS", dw > 6 ? p[6] : 0, dw > 7 ? p[7] : 0,
			    dw > 8 ? p[8] : 0, dw > 9 ? p[9] : 0);
			uint32_t c[3] = { 12, 0x21100d, s->sid };
			cmd_write(c);
		} else {
			LOG("t=%u D5 %s: EVENT %#x data %#x %#x", ms(), s->who, p[3], p[4], p[5]);
			if (p[3] == 1 || p[3] == 2) {   /* sys / session error */
				s->dead = true;
				s->errs++;
				sfr_log();
			}
		}
		break;
	default:
		break;
	}
	if (p[1] == s->want && s->want != 0) {
		s->hit = true;
		s->herr = p[1] == 0x221009 ? 0 : dw > 3 ? p[3] : 0;
		IOLockWakeup(s_vlock, &s->want, false);
	}
	return true;
}

static void
d5_pump(void *arg __unused, wait_result_t wr_ __unused)
{
	IOLockLock(s_vlock);
	for (;;) {
		drain();
		uint64_t dl;
		clock_interval_to_deadline(s_live != 0 ? 1 : 1000, kMillisecondScale, &dl);
		(void)IOLockSleepDeadline(s_vlock, &s_pump_ev, dl, THREAD_UNINT);
	}
}

/* end the Venus session and free its buffers (lock held); pool surfaces stay mapped */
static void
d5_teardown(struct d5sess *s)
{
	if (s->live) {
		const uint32_t stop[] = { 12, 0x211003, s->sid }, rel[] = { 12, 0x21100c, s->sid }, end[] = { 12, 0x10008, s->sid };
		if (!s->dead) {
			(void)(d5_cmd(s, stop, 0x221003, "STOP") && d5_cmd(s, rel, 0x22100a, "RELEASE_RESOURCES"));
		}
		(void)d5_cmd(s, end, 0x20007, "SESSION_END");
		s->live = false;
		s_live--;
		LOG("t=%u D5 %s: session ended: %u frames, %u done, %u FBDs, %u errors, %u index mismatches, %u copied,"
		    " %u us per frame", ms(), s->who, s->frames, s->done, s->fbds, s->errs, s->mism, s->copies,
		    s->fbds != 0 ? (unsigned)(s->dec_us / s->fbds) : 0);
	}
	for (unsigned i = 0; i < D5_NIN; i++) {
		d5_free(&s->in[i]);
		s->inbusy[i] = false;
	}
	for (unsigned i = 0; i < D5_NINT; i++) {
		d5_free(&s->intl[i]);
	}
	for (unsigned i = 0; i < D5_POOL; i++) {
		s->pool[i].queued = s->pool[i].held = false;
	}
	for (unsigned i = 0; i < D5_TAGS; i++) {
		s->tag[i].busy = false;
	}
	s->nin = s->nintl = 0;
}

static IOReturn
d5_create(struct d5sess *s, const uint8_t *in, uint32_t inlen, uint8_t *out, uint32_t outlen)
{
	if (inlen < 0xa4 || s->live) {
		return kIOReturnBadArgument;
	}
	uint32_t w = *(const uint32_t *)in, h = *(const uint32_t *)(in + 4), blob = *(const uint32_t *)(in + 8) & 0xffffff;
	uint32_t nal = *(const uint32_t *)(in + 0xc), codec = in[0x10], bsid = *(const uint32_t *)(in + 0xa0);
	for (unsigned i = 0; i < D5_POOL; i++) {
		d5_pool_unready(&s->pool[i]);           /* a new session: new layout */
	}
	s->nrel = 0;
	s->dead = false;
	s->codec = codec == 2 ? 0x2 : codec == 3 ? 0x2000 : 0;
	s->w = w;
	s->h = h;
	s->nal = nal;
	LOG("t=%u D5 %s: create %s %ux%u, NAL length %u, parameter sets %u bytes, bitstream surface %u, power %u", ms(), s->who,
	    codec == 2 ? "H.264" : codec == 3 ? "HEVC" : "?", w, h, nal, blob, bsid, in[0x11]);
	if (s->codec == 0 || w == 0 || h == 0 || w > 4096 || h > 4096 || (nal != 1 && nal != 2 && nal != 4)) {
		return kIOReturnUnsupported;
	}
	if (s->bs == NULL) {
		s->bs = sweet_surface_copy(bsid);
	}
	s->bsva = s->bs != NULL ? (uint8_t *)s->bs->kernelAddress() : NULL;
	s->bssize = s->bs != NULL ? s->bs->allocSize : 0;
	if (s->bsva == NULL || blob > s->bssize) {
		LOG("D5 %s: no bitstream surface", s->who);
		return kIOReturnBadArgument;
	}
	/* the parameter sets, as Annex B, are checked now and sent after START */
	uint32_t cfgmax = blob * 2 + 64, cfglen = 0, prof = 0;
	uint8_t *cfg = (uint8_t *)IOMallocData(cfgmax);
	if (cfg == NULL) {
		return kIOReturnNoMemory;
	}
	d5_flush(s->bsva, blob);
	cfglen = d5_annexb(s->bsva, blob, nal, cfg, cfgmax);
	if (!d5_profile_ok(s, cfg, cfglen, &prof)) {
		LOG("D5 %s: profile %u is not 4:2:0 8-bit: refused (software decoder)", s->who, prof);
		IOFreeData(cfg, cfgmax);
		return kIOReturnUnsupported;
	}
	s->ystride = (w + 127) & ~127u;
	s->ysc = (h + 31) & ~31u;
	s->uvsc = (((h + 1) >> 1) + 15) & ~15u;

	IOReturn ret = kIOReturnError;
	const uint32_t init[] = { 20, 0x10007, s->sid, 2, s->codec };
	const uint32_t gp[] = { 20, 0x211009, s->sid, 1, 0x202001 };
	const uint32_t load[] = { 12, 0x211001, s->sid }, start[] = { 12, 0x211002, s->sid };
	const struct vreq *rin, *rout;
	uint32_t v = 0;
	if (!d5_cmd(s, init, 0x20006, "SESSION_INIT")) {
		goto out;
	}
	s->live = true;
	s_live++;
	d5_prop(s, 0x1001, 1, w, h, 3);         /* FRAME_SIZE, input */
	d5_prop(s, 0x1003, 2, 0x2, 0, 2);       /* UNCOMPRESSED_FORMAT_SELECT: output NV12 */
	d5_prop(s, 0x201008, 2, 0x1000003, 0, 2);       /* BUFFER_ALLOC_MODE: output dynamic */
	d5_prop(s, 0x1203005, 0x1000002, 0, 0, 1);      /* VDEC_OUTPUT_ORDER: decode order (VideoToolbox reorders) */
	if (!d5_cmd(s, gp, 0x221009, "GET buffer requirements") || s->nreq == 0) {
		goto out;
	}
	rin = d5_req(s, 1);
	rout = d5_req(s, 2);
	if (rin == NULL || rout == NULL) {
		goto out;
	}
	/* the decoder's pool: H.264 min(v, 17) + 3 buffers, HEVC v + 3 */
	v = MAX(MAX(rout->cactual, rout->cmin), 4u) - 3;
	s->npool = s->codec == 0x2 ? MIN(v, 17u) + 3 : v + 3;
	if (s->npool > D5_POOL) {
		LOG("D5 %s: Venus wants %u outputs", s->who, s->npool);
		goto out;
	}
	s->insize = (MAX(rin->size, 0x10000u) + 0xfff) & ~0xfffu;
	s->nin = MIN(MAX(rin->cactual, rin->cmin), (uint32_t)D5_NIN);
	s->outsize = (MAX(rout->size, s->ystride * (s->ysc + s->uvsc)) + 0xfff) & ~0xfffu;
	d5_prop(s, 0x201001, 1, s->nin, 0, 2);          /* BUFFER_COUNT_ACTUAL, input */
	d5_prop(s, 0x201001, 2, s->npool, 0, 2);        /* BUFFER_COUNT_ACTUAL, output */
	d5_prop(s, 0x20100c, 2, s->outsize, 0, 2);      /* BUFFER_SIZE_ACTUAL, output */
	{
		static const uint32_t itypes[] = { 0x1000001, 0x1000005, 0x1000006, 4, 5 };
		uint32_t ikb = 0;
		for (unsigned k = 0; k < sizeof(itypes) / sizeof(itypes[0]); k++) {
			const struct vreq *r = d5_req(s, itypes[k]);
			if (r == NULL || r->size == 0) {
				continue;
			}
			for (uint32_t j = 0; j < MAX(r->cactual, 1u); j++) {
				struct d5buf *b = &s->intl[s->nintl];
				if (s->nintl >= D5_NINT || !d5_alloc(b, r->size)) {
					LOG("D5 %s: no memory for internal buffer %#x (%#x bytes)", s->who, r->type, r->size);
					goto out;
				}
				s->nintl++;
				const uint32_t sb[] = { 36, 0x11002, s->sid, r->type, b->size, 0, b->size, 1, b->iova };
				cmd_write(sb);
				ikb += b->size / 1024;
			}
		}
		for (unsigned i = 0; i < s->nin; i++) {
			if (!d5_alloc(&s->in[i], s->insize)) {
				goto out;
			}
		}
		LOG("t=%u D5 %s: Venus wants %u outputs of %#x (min %u, hold %u) -> pool %u, %u inputs of %#x, internal %u KB", ms(),
		    s->who, rout->cactual, rout->size, rout->cmin, rout->hold, s->npool, s->nin, s->insize, ikb);
	}
	if (!d5_cmd(s, load, 0x221001, "LOAD_RESOURCES") || !d5_cmd(s, start, 0x221002, "START")) {
		goto out;
	}
	if (cfglen != 0 && cfglen <= s->insize) {
		memcpy(s->in[0].va, cfg, cfglen);
		d5_flush(s->in[0].va, cfglen);
		s->inbusy[0] = true;
		const uint32_t etb[] = { 60, 0x211004, s->sid, 0, 0, 0x80, 0, 0, 0, s->insize, cfglen, 0xffffffffu, s->in[0].iova, 0, 0 };
		cmd_write(etb);
	}
	ret = kIOReturnSuccess;
out:
	IOFreeData(cfg, cfgmax);
	if (ret != kIOReturnSuccess) {
		LOG("D5 %s: create failed", s->who);
		d5_teardown(s);
		return ret;
	}
	if (out != NULL && outlen >= 0x48) {
		bzero(out, outlen);
		*(uint32_t *)(out + 0x00) = s->npool - 3;       /* DPB size */
		*(uint32_t *)(out + 0x08) = 1;                  /* context id */
		*(uint32_t *)(out + 0x10) = s->ystride / 16;    /* coded size: the pool's extended pixels */
		*(uint32_t *)(out + 0x14) = s->ysc / 16;
		*(uint32_t *)(out + 0x30) = 1;                  /* chroma_format_idc 4:2:0; full range, bit depths 0 */
	}
	return kIOReturnSuccess;
}

static IOReturn
d5_decode(struct d5sess *s, const uint8_t *in, uint32_t inlen)
{
	if (inlen < 0x18 || !s->live) {
		return kIOReturnNotReady;
	}
	uint32_t len = *(const uint32_t *)in, frame = *(const uint32_t *)(in + 4), idx = *(const uint32_t *)(in + 8);
	uint32_t ringoff = *(const uint32_t *)(in + 0x10), S = *(const uint32_t *)(in + 0x14);
	struct d5tag *t = &s->tag[frame % D5_TAGS];
	s->frames++;
	if (s->dead || idx >= s->npool || S == 0 || S + D5_RECS * D5_RECSZ > s->bssize || ringoff + len > S || t->busy) {
		LOG("D5 %s: decode frame %u refused (len %u pool %u ring %#x/%#x busy %u dead %u)", s->who, frame, len, idx, ringoff,
		    S, t->busy, s->dead);
		return kIOReturnBadArgument;
	}
	s->S = S;
	struct d5pool *p = &s->pool[idx];
	if (!d5_pool_ready(s, idx)) {
		return kIOReturnNoResources;
	}
	/* a free input buffer */
	int ib = -1;
	for (unsigned n = 0; n < 50 && ib < 0; n++) {
		for (unsigned i = 0; i < s->nin && ib < 0; i++) {
			ib = s->inbusy[i] ? -1 : (int)i;
		}
		if (ib < 0) {
			d5_nap(&s->inbusy, 10);
		}
	}
	if (ib < 0) {
		LOG("D5 %s: frame %u: no free input buffer", s->who, frame);
		return kIOReturnBusy;
	}
	struct d5buf *b = &s->in[ib];
	d5_flush(s->bsva + ringoff, len);       /* the plugin wrote it through its cached view */
	uint32_t n = d5_annexb(s->bsva + ringoff, len, s->nal, b->va, b->size);
	if (n == 0) {
		LOG("D5 %s: frame %u: bad sample (%u bytes at %#x: %02x %02x %02x %02x %02x %02x)", s->who, frame, len, ringoff,
		    s->bsva[ringoff], s->bsva[ringoff + 1], s->bsva[ringoff + 2], s->bsva[ringoff + 3], s->bsva[ringoff + 4],
		    s->bsva[ringoff + 5]);
		t->frame = frame;
		t->ringoff = ringoff;
		t->len = len;
		t->idx = idx;
		s->errs++;
		d5_complete(s, t, idx, kIOReturnError);
		return kIOReturnSuccess;
	}
	d5_flush(b->va, n);
	if (p->owed && !p->queued) {
		LOG("D5 %s: frame %u: pool %u handed out again before its release", s->who, frame, idx);
	}
	if (!p->queued && !p->held) {
		if (p->direct) {
			d5_flush(p->va + p->yoff, s->ystride * s->ysc + s->ystride * s->uvsc);   /* no dirty lines over Venus' writes */
		}
		uint32_t a = p->direct ? p->iova + p->yoff : p->copy.iova;
		const uint32_t ftb[] = { 44, 0x211005, s->sid, 0, 0, s->outsize, 0, idx, a, 0, 0 };
		cmd_write(ftb);
		p->queued = true;
	}
	p->owed = true;
	t->frame = frame;
	t->ringoff = ringoff;
	t->len = len;
	t->idx = idx;
	t->t = mach_absolute_time();
	t->busy = true;
	s->inbusy[ib] = true;
	const uint32_t etb[] = { 60, 0x211004, s->sid, 0, frame, 0x10, 0, 0, 0, b->size, n, frame, b->iova, 0, 0 };
	cmd_write(etb);
	IOLockWakeup(s_vlock, &s_pump_ev, false);
	return kIOReturnSuccess;
}

class AppleD5500 : public IOService {
	OSDeclareDefaultStructors(AppleD5500);
public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(AppleD5500, IOService);

bool
AppleD5500::start(IOService *provider)
{
	if (!IOService::start(provider)) {
		return false;
	}
	uint32_t hevc = 1;
	PE_parse_boot_argn("lv_d5_hevc", &hevc, sizeof(hevc));
	setProperty(kIOUserClientClassKey, "AppleD5500UserClient");
	setProperty("HEVCSupported", hevc != 0);
	registerService();
	return true;
}

class AppleD5500UserClient : public IOUserClient {
	OSDeclareDefaultStructors(AppleD5500UserClient);

	struct d5sess *fS;

public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
	IOReturn clientClose(void) APPLE_KEXT_OVERRIDE;
	IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
	    IOExternalMethodDispatch *dispatch, OSObject *target, void *reference) APPLE_KEXT_OVERRIDE;
	static IOReturn asyncDone(OSAsyncReference64 ref, io_user_reference_t *args, uint32_t n)
	{
		return sendAsyncResult64(ref, kIOReturnSuccess, args, n);   /* protected in IOUserClient */
	}
	static void asyncSet(OSAsyncReference64 ref, mach_port_t port, mach_vm_address_t cb, io_user_reference_t refcon)
	{
		setAsyncReference64(ref, port, cb, refcon);
	}
};

OSDefineMetaClassAndStructors(AppleD5500UserClient, IOUserClient);

static IOReturn
d5_async(OSAsyncReference64 ref, io_user_reference_t *args, uint32_t n)
{
	return AppleD5500UserClient::asyncDone(ref, args, n);
}

bool
AppleD5500UserClient::start(IOService *provider)
{
	if (!IOUserClient::start(provider)) {
		return false;
	}
	IOLockLock(s_vlock);
	fS = NULL;
	for (unsigned k = 0; k < D5_MAXS && fS == NULL; k++) {
		if (!d5s[k].used) {
			fS = &d5s[k];
			bzero(fS, sizeof(*fS));
			fS->used = true;
			fS->sid = D5_SID0 + k;
			char name[16];
			proc_selfname(name, sizeof(name));
			snprintf(fS->who, sizeof(fS->who), "%u/%s", k, name);
		}
	}
	IOLockUnlock(s_vlock);
	if (fS == NULL) {
		LOG("D5: all %u sessions in use: open refused", D5_MAXS);
		return false;
	}
	LOG("t=%u D5 %s: opened", ms(), fS->who);
	return true;
}

IOReturn
AppleD5500UserClient::clientClose(void)
{
	IOLockLock(s_vlock);
	if (fS != NULL) {
		d5_teardown(fS);
		for (unsigned i = 0; i < D5_POOL; i++) {
			d5_pool_drop(&fS->pool[i]);
		}
		OSSafeReleaseNULL(fS->bs);
		LOG("t=%u D5 %s: closed", ms(), fS->who);
		bzero(fS, sizeof(*fS));
		fS = NULL;
	}
	IOLockUnlock(s_vlock);
	terminate();
	return kIOReturnSuccess;
}

IOReturn
AppleD5500UserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
    __unused IOExternalMethodDispatch *dispatch, __unused OSObject *target, __unused void *reference)
{
	const uint8_t *in = (const uint8_t *)args->structureInput;
	uint32_t inlen = args->structureInputSize;
	uint8_t *out = (uint8_t *)args->structureOutput;
	uint32_t outlen = args->structureOutputSize;
	IOReturn ret = kIOReturnSuccess;
	if (fS == NULL) {
		return kIOReturnNotOpen;
	}
	if (in == NULL && args->structureInputDescriptor != NULL) {
		return kIOReturnBadArgument;            /* all inputs are small */
	}
	IOLockLock(s_vlock);
	struct d5sess *s = fS;
	switch (selector) {
	case 0:
		ret = d5_create(s, in, in != NULL ? inlen : 0, out, out != NULL ? outlen : 0);
		break;
	case 1:
		d5_teardown(s);
		if (out != NULL && outlen >= 4) {
			bzero(out, outlen);
			uint32_t n = 0;
			for (unsigned i = 0; i < s->nrel && 4 + 2 * (n + 1) <= outlen; i++) {
				*(uint16_t *)(out + 4 + 2 * n++) = s->rel[i];
				if (s->rel[i] < D5_POOL) {
					s->pool[s->rel[i]].owed = false;
				}
			}
			for (unsigned i = 0; i < D5_POOL && 4 + 2 * (n + 1) <= outlen; i++) {
				if (s->pool[i].owed) {
					*(uint16_t *)(out + 4 + 2 * n++) = (uint16_t)i;
					s->pool[i].owed = false;
				}
			}
			*(uint16_t *)(out + 2) = (uint16_t)n;
			LOG("t=%u D5 %s: destroyed, %u pool buffers released", ms(), s->who, n);
		}
		s->nrel = 0;
		break;
	case 2:
		ret = d5_decode(s, in, in != NULL ? inlen : 0);
		if (out != NULL) {
			bzero(out, outlen);
		}
		break;
	case 3: {
		if (in == NULL || inlen < 8) {
			ret = kIOReturnBadArgument;
			break;
		}
		uint32_t idx = *(const uint32_t *)in, id = *(const uint32_t *)(in + 4);
		SweetSurface *f = sweet_surface_copy(id);
		if (f == NULL) {
			ret = kIOReturnBadArgument;
		} else if (idx == D5_BITSTREAM) {
			OSSafeReleaseNULL(s->bs);
			s->bs = f;
			s->bsva = (uint8_t *)f->kernelAddress();
			s->bssize = f->allocSize;
		} else if (idx < D5_POOL) {
			if (s->pool[idx].queued || s->pool[idx].held) {
				LOG("D5 %s: map over pool %u while Venus has it", s->who, idx);
			}
			d5_pool_drop(&s->pool[idx]);
			s->pool[idx].surf = f;
		} else {
			f->release();
			ret = kIOReturnBadArgument;
		}
		break;
	}
	case 4: {
		uint32_t idx = in != NULL && inlen >= 4 ? *(const uint32_t *)in : ~0u;
		if (idx < D5_POOL) {
			if (s->pool[idx].queued || s->pool[idx].held) {
				LOG("D5 %s: unmap of pool %u while Venus has it", s->who, idx);
			}
			d5_pool_drop(&s->pool[idx]);
		} else if (idx == D5_BITSTREAM) {
			OSSafeReleaseNULL(s->bs);
			s->bsva = NULL;
			s->bssize = 0;
		}
		break;
	}
	case 5:
		ret = kIOReturnUnsupported;             /* no protected content */
		break;
	case 7:
		if (args->asyncWakePort == MACH_PORT_NULL || in == NULL || inlen < 16) {
			ret = kIOReturnBadArgument;
			break;
		}
		bzero(s->ref, sizeof(s->ref));
		for (uint32_t i = 0; i < args->asyncReferenceCount && i < kOSAsyncRef64Count; i++) {
			s->ref[i] = args->asyncReference[i];
		}
		asyncSet(s->ref, args->asyncWakePort, *(const uint64_t *)in, *(const uint64_t *)(in + 8));
		s->hasref = true;
		break;
	default:
		ret = kIOReturnUnsupported;
		break;
	}
	IOLockUnlock(s_vlock);
	if (ret != kIOReturnSuccess && selector != 5) {
		LOG("D5 %s: selector %u -> %#x", s->who, selector, ret);
	}
	return ret;
}

/* level 7: the pump and the service */
static void
d5_start(void)
{
	PE_parse_boot_argn("lv_d5_direct", &s_d5_direct, sizeof(s_d5_direct));
	PE_parse_boot_argn("lv_d5_log", &s_d5_log, sizeof(s_d5_log));
	if (!s_iommu) {
		LOG("D5: no IOMMU: AppleD5500 not published");
		return;
	}
	s_vlock = IOLockAlloc();
	thread_t t;
	if (s_vlock == NULL || kernel_thread_start(d5_pump, NULL, &t) != KERN_SUCCESS) {
		return;
	}
	thread_set_thread_name(t, "lavender_venus_pump");
	thread_deallocate(t);
	AppleD5500 *svc = OSTypeAlloc(AppleD5500);
	IOService *root = IOService::getPlatform();
	if (svc == NULL || root == NULL || !svc->init() || !svc->attach(root) || !svc->start(root)) {
		LOG("D5: AppleD5500 did not start");
		OSSafeReleaseNULL(svc);
		return;
	}
	svc->release();
	LOG("t=%u AppleD5500 published (Venus decodes for VideoToolbox)", ms());
}

/* ---------------------------------------------------------------- start */
'''
patch(VENUS, '/* ---------------------------------------------------------------- start */\n', D5)

patch(VENUS, '''	uint32_t codecs = 3;
	PE_parse_boot_argn("lv_venus_codec", &codecs, sizeof(codecs));''', '''	uint32_t codecs = level >= 7 ? 0 : 3;   /* level 7: the test decode only when asked for */
	PE_parse_boot_argn("lv_venus_codec", &codecs, sizeof(codecs));''')
patch(VENUS, '''			(void)test_decode(&tstreams[k]);
		}
	}
}''', '''			(void)test_decode(&tstreams[k]);
		}
	}
	if (level >= 7) {
		d5_start();
	}
}''')
patch(VENUS, ' * Stage 2 (xnu/src/mk_venus2.py, lv_venus=6): H.264 and HEVC test decode sessions, CRC-checked.\n',
      ' * Stage 2 (xnu/src/mk_venus2.py, lv_venus=6): H.264 and HEVC test decode sessions, CRC-checked.\n'
      ' * Stage 3a (mk_venus3.py): a translating Venus SMMU bank. Stage 3b (mk_venus4.py, lv_venus=7): AppleD5500\n'
      ' * for VideoToolbox on Venus sessions.\n')
print('mk_venus4: ok')
