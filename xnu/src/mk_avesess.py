r"""lavender: AppleAVE2Driver, stage 2 - the frames go to the Venus encoder (after patch 1414).

Stage 1 (mk_ave.py) answered the session set-up of VideoToolbox's hardware encoder and refused every frame.
Patch 1413 (mk_venusenc.py) gave Venus encoder sessions with three entry points and proved them with synthetic
pictures. This patch joins the two: a client of AppleAVE2Driver gets a Venus session at its init call, each
encode call hands one picture to it, and what Venus returns is laid out the way the encoder bundle reads it.

What a client's calls do now (LavenderAve.cpp):
  sel 3 / sel 4  the configuration fields the session is planned from are logged, decoded and as raw words
         (their places in the struct are known for the size only; the others are read with a range check, and
         a value out of range means "not found": the boot-arg default is used and the log says which it was).
  sel 4  (init) plans the session - codec from sel 0, size, frame rate, rate control (off with a fixed QP, or
         VBR at the configured bit rate), key frame distance (every frame for a still / tile session) - and
         opens the Venus session inside the call. If Venus refuses, the call itself fails: the bundle checks
         only the call's result before it waits for the completion, and an error sent through the completion
         port would leave it waiting for its timeout.
  sel 7  (encode, does not wait) reads the frame's slot: input surface, time stamp, key frame request, tile
         offset. The picture's two planes go to lv_venc_frame, which copies them into Venus's layout before
         it returns, so the surface is needed only during the call. Pool surfaces are read through the pool's
         cacheable view (a read through the write-combined one is ~90 ns a byte), with the window's cache
         lines dropped first. A window that leaves the surface, or a surface smaller than the session, is
         first copied into a private picture with the last row / column repeated. When the very first
         picture is smaller than the configured size by less than a block (1080 lines in a 1088 session),
         the Venus session is opened again at the picture's size, so Venus writes the cropping itself.
  frame done (Venus's pump thread): the access unit is split into NAL units. Parameter sets are kept from
         the first key frame (Venus puts them in front of every key frame) and written once, with 4-byte
         start codes, into the session's parameter-set surface. Slice NAL units go back to back from offset 0
         of a coded buffer, each with a 4-byte start code and without the zero bytes Venus pads its buffers
         with; their sizes go into the matching coded header, and the slot gets the coded buffer's index,
         the frame type, the NAL unit type and the size of the parameter sets in bits. Then the completion
         { seq, 0, 0 } is sent. Everything written is flushed: the bundle maps these surfaces on its own.
         A frame Venus dropped or failed completes with result 0 and frame type "dropped", never as an error.
  sel 6  (complete frames) answers once no frame is in Venus (the call waits for that, lv_venc_wait ms at
         most; after that the session is ended and what was lost completes as dropped).
  sel 5 / sel 1 / client close  end the Venus session; frames still in it complete as aborted.

Two locks per client: one serialises what talks to Venus (init, encode, stop: lv_venc_frame is not made for
two callers on one session), one guards the frames in flight. The completion runs with Venus's lock held, so
no Venus call is ever made with the second lock held.

LavenderVenus.cpp: four encoder sessions instead of two (the camera opens three clients), and
lv_venc_copy_us(): what the copy of the last picture took, for the log.

Not here: B frames (P only: frames complete in the order they came), the QP range of the rate control,
profile / level / colour description from the configuration (Venus's own parameter sets are the stream),
the MainStill profile, input without the copy.

boot-args:
  lv_venc=N       1 (default) frames are encoded; 0 = stage 1: no Venus session, sel 7 refused
  lv_venc_qp=N    the fixed QP when rate control is off and the configuration gave none (default 26; the
                  same boot-arg is the test encode's QP)
  lv_venc_qs=N    where that QP is taken from: 0 (default) the configuration's fixed-QP field, then its
                  initial I QP, then lv_venc_qp; 1 = lv_venc_qp only; 2 = the initial I QP only; 3 = the
                  fixed-QP field only (2 and 3 fall back to lv_venc_qp when the field is out of 10..51)
  lv_venc_rc=N    0 (default) from the configuration; 1 = rate control off for every session; 2 = VBR for
                  every session
  lv_venc_gop=N   0 (default) from the configuration; N = a key frame every N frames (1: every frame)
  lv_venc_fit=N   1 (default) open the Venus session again at the first picture's size, see above; 0 = pad
  lv_venc_wait=N  how long sel 6 waits for the frames in Venus, ms (default 3000)
  lv_venc_log=N   frames per session logged in full (default 16; the same boot-arg is Venus's count of
                  logged output buffers)
Lines: "LV AVE: client N init: ...", "... frame F seq S: surface I -> Venus tag T ...", "... frame F seq S
done: type T nal N bytes B in coded P ...", "... ENC session ended (why): ...".

usage: python mk_avesess.py XNU_TREE   (after mk_ave.py and mk_venusenc.py)
"""
import sys

tree = sys.argv[1]


def load(name):
    return open(f'{tree}/iokit/Kernel/arm/{name}', newline='').read()


def store(name, text):
    open(f'{tree}/iokit/Kernel/arm/{name}', 'w', newline='\n').write(text)


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


# ---------------------------------------------------------------- LavenderVenus.cpp
s = load('LavenderVenus.cpp')

# the camera has three encoder clients open at a time (512x512 tiles, the movie, 320x240 tiles)
sub('''#define VE_MAXS             2
''', '''#define VE_MAXS             4                   /* lavender (mk_avesess.py): the camera opens three */
''')

sub('''extern "C" void lv_venc_close(void *enc);

struct vetag {''', '''extern "C" void lv_venc_close(void *enc);
extern "C" uint32_t lv_venc_copy_us(void *enc);         /* mk_avesess.py */

struct vetag {''')

sub('''	uint32_t bytes, maxus;
	uint64_t enc_us;
};
''', '''	uint32_t bytes, maxus;
	uint64_t enc_us;
	uint32_t copyus;                        /* lavender (mk_avesess.py): the last picture's copy and flush */
};
''')

sub('''	const struct d5buf *b = &e->in[i];
	uint8_t *c = b->va + e->ystride * e->ysc;
	for (uint32_t r = 0; r < e->h; r++) {''', '''	const struct d5buf *b = &e->in[i];
	uint8_t *c = b->va + e->ystride * e->ysc;
	uint64_t tcopy = mach_absolute_time();  /* lavender (mk_avesess.py): for lv_venc_copy_us */
	for (uint32_t r = 0; r < e->h; r++) {''')

sub('''	d5_flush(b->va, e->ystride * (e->ysc + e->uvsc));
	if (key && e->frames != 0) {''', '''	d5_flush(b->va, e->ystride * (e->ysc + e->uvsc));
	e->copyus = us_since(tcopy);
	if (key && e->frames != 0) {''')

sub('''/* frames still in flight complete as LV_VENC_FAILED before this returns */
extern "C" void
lv_venc_close(void *enc)''', '''/*
 * lavender (mk_avesess.py): what the copy of the last picture into Venus's layout took, with its cache flush
 * and without the wait for a free input buffer, in microseconds. For the caller's log: reading the source is
 * the part that is slow when the caller's pointers are a write-combined view.
 */
extern "C" uint32_t
lv_venc_copy_us(void *enc)
{
	uint32_t us = 0;
	if (s_ve_ready) {
		IOLockLock(s_vlock);
		struct vesess *e = ve_of(enc);
		us = e != NULL ? e->copyus : 0;
		IOLockUnlock(s_vlock);
	}
	return us;
}

/* frames still in flight complete as LV_VENC_FAILED before this returns */
extern "C" void
lv_venc_close(void *enc)''')

store('LavenderVenus.cpp', s)

# ---------------------------------------------------------------- LavenderAve.cpp
s = load('LavenderAve.cpp')

sub(''' * lavender (xnu/src/mk_ave.py): AppleAVE2Driver - the video encoder service of VideoToolbox (lv_ave, default 1).
 */''', ''' * lavender (xnu/src/mk_ave.py): AppleAVE2Driver - the video encoder service of VideoToolbox (lv_ave, default 1).
 * Stage 2 (xnu/src/mk_avesess.py): a client's session is a Venus encoder session (lv_venc, default 1).
 */''')

sub('''#include <libkern/OSAtomic.h>
#include "SweetSurface.h"
''', '''#include <libkern/OSAtomic.h>
#include <sys/param.h>
#include "SweetSurface.h"
''')

sub('''extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);

#define LOG''', '''extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);
extern "C" void *topaz_gpu_pool_cached(uint64_t pa);    /* TopazAdreno.cpp (mk_fbyuv.py) */

/* lavender (mk_avesess.py): the encoder sessions of LavenderVenus.cpp (mk_venusenc.py), as declared there */
#define LV_VENC_H264        1
#define LV_VENC_HEVC        2
#define LV_VENC_ALLINTRA    0x1u                /* open flags: no P frames; bits 16..31: frames per key frame */
#define LV_VENC_PARAMS      0                   /* what a completion carries: the parameter sets alone, */
#define LV_VENC_IDR         1                   /* a picture of this kind (higher values: dropped, failed) */
#define LV_VENC_I           2
#define LV_VENC_P           3
#define LV_VENC_B           4
typedef void (*lv_venc_done_t)(void *ctx, uint32_t kind, const uint8_t *bits, uint32_t len, uint64_t pts);
extern "C" void *lv_venc_open(uint32_t codec, uint32_t w, uint32_t h, uint32_t fps, uint32_t bitrate, uint32_t qp,
    uint32_t flags);
extern "C" IOReturn lv_venc_frame(void *enc, const uint8_t *y, uint32_t ybpr, const uint8_t *uv, uint32_t uvbpr,
    uint64_t pts_us, bool key, lv_venc_done_t done, void *ctx);
extern "C" void lv_venc_close(void *enc);
extern "C" uint32_t lv_venc_copy_us(void *enc);

#define LOG''')

sub('''static volatile SInt32 s_ave_n;
static volatile SInt32 s_ave_client;
''', '''static volatile SInt32 s_ave_n;
static volatile SInt32 s_ave_client;

/* lavender (mk_avesess.py): the boot-args of the Venus session behind a client (read in lv_ave_start) */
static uint32_t s_venc = 1, s_venc_qp = 26, s_venc_qs, s_venc_rc, s_venc_gop, s_venc_fit = 1, s_venc_wait = 3000;
static uint32_t s_venc_log = 16;

#define AVE_PLANES      20u                     /* coded buffers / coded headers of a session */
#define AVE_SLICES      32u                     /* slice records of a coded header */
#define AVE_HDR_MIN     (0x180u + (AVE_SLICES + 1) * 0x220u)
#define AVE_PSMAX       1024u                   /* VPS + SPS + PPS with their start codes */
#define AVE_DROPPED     4u                      /* the slot's frame type of a frame without bytes */

class AppleAVE2UserClient;

struct ave_fly {                                /* a frame in Venus, by its mailbox slot */
	AppleAVE2UserClient *uc;
	bool busy, say;
	uint32_t seq, fno, tag, plane, codedsize;
	uint64_t t0;                            /* sel 7 came */
	uint8_t *slot, *coded, *hdr;
	SweetSurface *codedS, *hdrS;
};

struct ave_cfg {                                /* the configuration fields of sel 3 / sel 4 a session is planned from */
	bool got;
	uint32_t bitrate, idr, kfi_ms, fps, rcflag, framedrop, softmin, softmax, usage, qpi, qpp, qpb;
	uint32_t rcdrv, fixqp, minqp, maxqp, closed, w, h, bframes, smflag, smnum, codec, tile;
};
''')

sub('''	uint64_t fCb, fRefcon;
	task_t fTask;
public:
''', '''	uint64_t fCb, fRefcon;
	task_t fTask;
	/*
	 * lavender (mk_avesess.py): the Venus session. fSubmit serialises what talks to Venus (init, encode, stop);
	 * fLock guards the frames in flight and is never held across a Venus call (the completion takes it with
	 * Venus's lock held).
	 */
	IOLock *fSubmit, *fLock;
	void *fEnc;
	bool fHevc, fTile, fClosing, fPsOut;
	uint32_t fW, fH, fFps, fBitrate, fQp, fFlags;
	uint32_t fCoded[AVE_PLANES], fHdrs[AVE_PLANES], fPsId, fNext;
	SweetSurface *fCodedS[AVE_PLANES], *fHdrS[AVE_PLANES], *fPsS, *fMbS;
	uint8_t *fPsVa, *fMbVa;
	uint8_t fPs[AVE_PSMAX];                 /* the parameter sets of the session, 4-byte start codes */
	uint32_t fPsLen, fPsMask;
	struct ave_fly fFly[AVE_SLOTS];
	uint32_t fInflight, fTag, fSeen, fFrames, fDone, fDropped, fPadded, fSaid;
	uint64_t fBytes, fUs, fPts0, fPtsLast;
	uint8_t *fPad;                          /* a picture padded to the session's size */
	uint32_t fPadSize;
public:
''')

sub('''	void complete(uint32_t seq, IOReturn r);
	uint8_t *slot(uint32_t seq, SweetSurface **hold);
};
''', '''	void complete(uint32_t seq, IOReturn r);
	uint8_t *slot(uint32_t seq, SweetSurface **hold);
	/* lavender (mk_avesess.py) */
	void free(void) APPLE_KEXT_OVERRIDE;
	IOReturn sessionOpen(const struct ave_cfg *c, const uint8_t *hdr);
	void sessionEnd(bool abort, const char *why);
	IOReturn encode(uint32_t seq, uint32_t fno, const uint8_t *s, bool say);
	void frameDone(struct ave_fly *f, uint32_t kind, const uint8_t *bits, uint32_t len);
	void keepParams(const uint8_t *nal, uint32_t n, uint32_t bit);
	uint32_t waitIdle(uint32_t msec);
};
''')

sub('''	fTask = owningTask;
	fType = type;
''', '''	fTask = owningTask;
	fType = type;
	fSubmit = IOLockAlloc();                /* lavender (mk_avesess.py) */
	fLock = IOLockAlloc();
	if (fSubmit == NULL || fLock == NULL) {
		return false;                   /* (free() takes what was allocated) */
	}
''')

sub('''		LOG("client %u closed by %s", fClient, fWho);
	}
	terminate();
''', '''		LOG("client %u closed by %s", fClient, fWho);
	}
	/* lavender (mk_avesess.py): the client is gone (or was killed): its Venus session ends with it */
	IOLockLock(fSubmit);
	sessionEnd(true, "client closed");
	IOLockUnlock(fSubmit);
	terminate();
''')

CODE = r'''/* ---------------------------------------------------------------- lavender (mk_avesess.py): the Venus session */

static uint32_t
ave_us(uint64_t t)
{
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time() - t, &ns);
	return (uint32_t)(ns / 1000);
}

/*
 * a word the bundle reads through its own mapping. The kernel's view of the surface may be cached: its stale
 * line is dropped first (the other bytes of the line are the bundle's), the new one is written out after.
 */
static void
ave_p32(uint8_t *p, uint32_t off, uint32_t v)
{
	sweet_dcache_flush((vm_offset_t)(p + off), 4);
	memcpy(p + off, &v, 4);
	sweet_dcache_flush((vm_offset_t)(p + off), 4);
}

/* an IEEE double as thousandths (no floating point here); 0 when negative, tiny, huge or not a number */
static uint32_t
ave_double_ms(uint64_t bits)
{
	int e = (int)((bits >> 52) & 0x7ff) - 1023;
	uint64_t m = (bits & 0xfffffffffffffull) | (1ull << 52);
	if ((bits >> 63) != 0 || e < -11 || e > 16) {
		return 0;
	}
	return (uint32_t)((m * 1000 + (1ull << (51 - e))) >> (52 - e));
}

static void
ave_words(const char *what, uint32_t base, const uint8_t *p, uint32_t n)
{
	for (uint32_t i = 0; i + 32 <= n; i += 32) {
		LOG("  %s +%#x: %08x %08x %08x %08x %08x %08x %08x %08x", what, base + i, ave_u32(p, i), ave_u32(p, i + 4),
		    ave_u32(p, i + 8), ave_u32(p, i + 12), ave_u32(p, i + 16), ave_u32(p, i + 20), ave_u32(p, i + 24),
		    ave_u32(p, i + 28));
	}
}

/*
 * The configuration of sel 3 / sel 4, as far as a session is planned from it. Only the size's place is proven;
 * the other places come from the order of the bundle's own settings dump, so every value is logged (decoded
 * and as the raw words around it) and used only inside a range that makes sense.
 */
static void
ave_cfg_read(IOExternalMethodArguments *args, struct ave_cfg *c, bool say)
{
	uint8_t a[0xa0], b[0x80], d[0x80], m[8];
	uint64_t kfi;
	bzero(c, sizeof(*c));
	bzero(a, sizeof(a));
	bzero(b, sizeof(b));
	bzero(d, sizeof(d));
	bzero(m, sizeof(m));
	bool ga = ave_in(args, 0x348, a, sizeof(a)), gb = ave_in(args, 0xaa0, b, sizeof(b));
	bool gd = ave_in(args, 0x10a40, d, sizeof(d)), gm = ave_in(args, 0x10840, m, sizeof(m));
	c->got = ga && gb;
	c->bitrate = ave_u32(a, 0x00);          /* +0x348 */
	c->idr = ave_u32(a, 0x04);              /* +0x34c */
	memcpy(&kfi, a + 0x08, 8);              /* +0x350, a double of seconds */
	c->kfi_ms = ave_double_ms(kfi);
	c->fps = ave_u32(a, 0x1c);              /* +0x364 */
	c->rcflag = ave_u32(a, 0x20);           /* +0x368 */
	c->framedrop = a[0x4a];                 /* +0x392 */
	c->softmin = ave_u32(a, 0x58);          /* +0x3a0 */
	c->softmax = ave_u32(a, 0x5c);
	c->usage = ave_u32(a, 0x80);            /* +0x3c8 */
	c->qpi = ave_u32(a, 0x84);              /* +0x3cc */
	c->qpp = ave_u32(a, 0x88);
	c->qpb = ave_u32(a, 0x8c);
	c->rcdrv = ave_u32(b, 0x04);            /* +0xaa4 */
	c->fixqp = ave_u32(b, 0x08);            /* +0xaa8 */
	c->minqp = ave_u32(b, 0x0c);
	c->maxqp = ave_u32(b, 0x10);
	c->closed = ave_u32(b, 0x14);           /* +0xab4 */
	c->w = ave_u32(b, 0x58);                /* +0xaf8 (proven) */
	c->h = ave_u32(b, 0x5c);
	c->bframes = ave_u32(b, 0x70);          /* +0xb10 */
	c->smflag = ave_u32(m, 0);              /* +0x10840 */
	c->smnum = ave_u32(m, 4);
	c->codec = ave_u32(d, 0x04);            /* +0x10a44 */
	c->tile = d[0x69];                      /* +0x10aa9 */
	if (!say) {
		return;
	}
	LOG("  cfg%s: bit rate %u, key frame period %u, interval %u ms, frame rate %#x, rc flag %#x, frame drop %u,"
	    " soft QP %u..%u, usage %#x, initial QP %u %u %u", c->got ? "" : " (NOT READ)", c->bitrate, c->idr, c->kfi_ms,
	    c->fps, c->rcflag, c->framedrop, c->softmin, c->softmax, c->usage, c->qpi, c->qpp, c->qpb);
	LOG("  cfg: rc driver %#x, fixed QP %u, QP %u..%u, closed GOP %#x, size %ux%u, B frames %u, slice map %u/%u,"
	    " codec %u, tile flag %u", c->rcdrv, c->fixqp, c->minqp, c->maxqp, c->closed, c->w, c->h, c->bframes, c->smflag,
	    c->smnum, c->codec, c->tile);
	if (ga) {
		ave_words("cfg", 0x348, a, sizeof(a));
	}
	if (gb) {
		ave_words("cfg", 0xaa0, b, sizeof(b));
	}
	if (gd) {
		ave_words("cfg", 0x10a40, d, sizeof(d));
	}
	if (gm) {
		LOG("  cfg +0x10840: %08x %08x", ave_u32(m, 0), ave_u32(m, 4));
	}
}

/* step 0: what the encoder has to read - where the input's memory is and how its planes lie */
static void
ave_input_lines(uint32_t id)
{
	SweetSurface *s = id ? sweet_surface_copy(id) : NULL;
	if (s == NULL) {
		return;
	}
	LOG("  input memory: %s by %s, %u planes, surface offset %u, bytes per row %u, cache mode %#x, %u bytes",
	    s->gpuPool ? "GPU pool" : s->arenaChunk >= 0 ? "arena" : s->wrapped ? "client memory" : s->scanoutPhys != 0 ?
	    "scanout pool" : "own pages", s->creator, s->planeCount, s->offset, s->bytesPerRow, s->cacheMode, s->allocSize);
	for (uint32_t i = 0; i < s->planeCount && i < 3; i++) {
		const struct sweet_surface_plane *p = &s->planes[i];
		LOG("  input plane %u: %ux%u, bytes per row %u, offset %u, size %u, element %u", i, p->width, p->height,
		    p->bytesPerRow, p->offset, p->size, p->bytesPerElement);
	}
	s->release();
}

/* step 0: the per-frame data of a slot */
static void
ave_frame_line(const uint8_t *s)
{
	int64_t pv, dv;
	int32_t pt, dt;
	memcpy(&pv, s + 0x6a0, 8);
	memcpy(&pt, s + 0x6a8, 4);
	memcpy(&dv, s + 0x6b8, 8);
	memcpy(&dt, s + 0x6c0, 4);
	LOG("  frame data: force key %u, user type %u, tile offset %u,%u, final %u, pts %lld/%d flags %#x, duration %lld/%d",
	    ave_u32(s, 0x710), ave_u32(s, 0x7cc), ave_u32(s, 0xa44), ave_u32(s, 0xa48), ave_u32(s, 0xa54), pv, pt,
	    ave_u32(s, 0x6ac), dv, dt);
}

/*
 * The pixels of a surface for CPU reads. Surfaces from the GPU pool (the camera's frames) are write-combined
 * in the kernel's view, where a read costs ~90 ns a byte: they are read through the pool's cacheable view, as
 * AppleM2ScalerCSCDriver and AppleJPEGDriver do. The caller drops the cache lines of what it reads.
 */
static const uint8_t *
ave_view(SweetSurface *s, const char **how)
{
	const uint8_t *va = (const uint8_t *)s->kernelAddress();
	*how = "kernel view";
	if (s->gpuPool && s->scanoutPhys != 0 && s->memory != NULL && s->memory->getLength() < (1ull << 31)) {
		const uint8_t *c = (const uint8_t *)topaz_gpu_pool_cached(s->scanoutPhys);
		if (c != NULL) {
			va = c;
			*how = "pool view";
		}
	}
	return va;
}

/* rows x cols bytes were written by a device or through another mapping: drop their cache lines before the read */
static void
ave_fresh(const uint8_t *p, uint32_t bpr, uint32_t rows, uint32_t cols)
{
	if (rows == 0 || cols == 0) {
		return;
	}
	if (cols + 256 >= bpr) {
		sweet_dcache_flush((vm_offset_t)p, (rows - 1) * bpr + cols);
		return;
	}
	for (uint32_t r = 0; r < rows; r++) {
		sweet_dcache_flush((vm_offset_t)(p + (size_t)r * bpr), cols);
	}
}

/*
 * The window at (x, y) of a two-plane 4:2:0 picture of sw x sh (sch chroma rows) as a w x h picture with both
 * planes w bytes a row: what lies outside the source repeats its last row and column. x, y and w are even.
 */
static void
ave_pad(uint8_t *dst, uint32_t w, uint32_t h, const uint8_t *sy, uint32_t ybpr, const uint8_t *suv, uint32_t uvbpr,
    uint32_t sw, uint32_t sh, uint32_t sch, uint32_t x, uint32_t y)
{
	uint32_t cw = (sw + 1) & ~1u, n = MIN(w, sw - x), cn = MIN(w, cw - x), ch = (h + 1) / 2;
	uint32_t cy0 = MIN(y / 2, sch - 1), cy1 = MIN(y / 2 + ch, sch);
	uint8_t *d = dst;
	ave_fresh(sy + (size_t)y * ybpr + x, ybpr, MIN(h, sh - y), n);
	ave_fresh(suv + (size_t)cy0 * uvbpr + x, uvbpr, cy1 > cy0 ? cy1 - cy0 : 1, cn);
	for (uint32_t r = 0; r < h; r++, d += w) {
		memcpy(d, sy + (size_t)MIN(y + r, sh - 1) * ybpr + x, n);
		if (n < w) {
			memset(d + n, d[n - 1], w - n);
		}
	}
	for (uint32_t r = 0; r < ch; r++, d += w) {
		memcpy(d, suv + (size_t)MIN(y / 2 + r, sch - 1) * uvbpr + x, cn);
		for (uint32_t i = cn; i < w; i += 2) {
			d[i] = d[cn - 2];
			d[i + 1] = d[cn - 1];
		}
	}
}

/*
 * The next NAL unit of an Annex-B buffer from *pos on: where its header byte is and its length. A start code is
 * 00 00 01; a zero before it (the 4-byte form) and any other zero that trails a unit are not part of the unit
 * (its last byte is never zero), which also takes off the zeroes an encoder pads its buffer with. False at the end.
 */
static bool
ave_nal(const uint8_t *b, uint32_t len, uint32_t *pos, uint32_t *start, uint32_t *n)
{
	uint32_t i = *pos;
	while (i + 3 <= len && !(b[i] == 0 && b[i + 1] == 0 && b[i + 2] == 1)) {
		i++;
	}
	if (i + 3 > len) {
		return false;
	}
	uint32_t s = i + 3, e = s;
	while (e + 3 <= len && !(b[e] == 0 && b[e + 1] == 0 && b[e + 2] == 1)) {
		e++;
	}
	if (e + 3 > len) {
		e = len;
	}
	*pos = e;
	while (e > s && b[e - 1] == 0) {
		e--;
	}
	*start = s;
	*n = e - s;
	return true;
}

/* the frame's time in microseconds from the slot's time stamp (value / timescale); false: there is none */
static bool
ave_pts_us(const uint8_t *s, uint64_t *us)
{
	int64_t v;
	int32_t ts;
	memcpy(&v, s + 0x6a0, 8);
	memcpy(&ts, s + 0x6a8, 4);
	if (v < 0 || ts <= 0) {
		return false;
	}
	uint64_t uv = (uint64_t)v, uts = (uint64_t)ts;
	*us = uv / uts * 1000000u + uv % uts * 1000000u / uts;
	return true;
}

/* Venus's completion: its pump thread, its lock held, no lv_venc_* call from here */
static void
ave_done(void *ctx, uint32_t kind, const uint8_t *bits, uint32_t len, __unused uint64_t pts)
{
	struct ave_fly *f = (struct ave_fly *)ctx;
	f->uc->frameDone(f, kind, bits, len);
}

void
AppleAVE2UserClient::free(void)
{
	if (fSubmit != NULL && fLock != NULL) {
		IOLockLock(fSubmit);
		sessionEnd(true, "client freed");
		IOLockUnlock(fSubmit);
	}
	if (fSubmit != NULL) {
		IOLockFree(fSubmit);
	}
	if (fLock != NULL) {
		IOLockFree(fLock);
	}
	IOUserClient::free();
}

/* until no frame is in Venus, msec at most; what is still there (0: idle) */
uint32_t
AppleAVE2UserClient::waitIdle(uint32_t msec)
{
	uint64_t dl;
	clock_interval_to_deadline(msec, kMillisecondScale, &dl);
	IOLockLock(fLock);
	while (fInflight != 0) {
		if (IOLockSleepDeadline(fLock, &fInflight, dl, THREAD_UNINT) == THREAD_TIMED_OUT) {
			break;
		}
	}
	uint32_t left = fInflight;
	IOLockUnlock(fLock);
	return left;
}

/*
 * sel 4 (fSubmit held): plan the session from the configuration and open it in Venus. An error is the call's
 * result - the bundle looks at that before it waits for the completion.
 */
IOReturn
AppleAVE2UserClient::sessionOpen(const struct ave_cfg *c, const uint8_t *hdr)
{
	char rc[64], key[64];
	const char *qsrc = "lv_venc_qp", *gsrc = "the frame rate";
	uint64_t t0 = mach_absolute_time();

	sessionEnd(true, "a new init");         /* (an init on a live session: the old one goes) */
	if (fCodec > 1 || c->w < 64 || c->h < 64 || c->w > 4096 || c->h > 4096 || ((c->w | c->h) & 1) != 0) {
		LOG("client %u init: codec %u, %ux%u: not a session Venus can have", fClient, fCodec, c->w, c->h);
		return kIOReturnUnsupported;
	}
	fHevc = fCodec == 1;
	fW = c->w;
	fH = c->h;
	/*
	 * A still (tile) session has no frame rate, a key frame period of 1 or the tile flag: every picture is a key
	 * frame there, and a wrong "movie" would put P frames into a photo, so any of the three decides.
	 */
	bool fpsok = c->fps >= 1 && c->fps <= 240;
	uint32_t gop;
	fFps = fpsok ? c->fps : 30;
	fTile = !fpsok || c->idr == 1 || c->tile == 1;
	if (s_venc_gop != 0) {
		gop = MIN(s_venc_gop, 0xffffu);
		gsrc = "lv_venc_gop";
	} else if (fTile) {
		gop = 1;
	} else if (c->idr >= 2 && c->idr <= 600) {
		gop = c->idr;
		gsrc = "the period field";
	} else if (c->kfi_ms != 0 && c->kfi_ms <= 60000) {
		gop = MAX((c->kfi_ms * fFps + 500) / 1000, 1u);
		gsrc = "the interval field";
	} else {
		gop = fFps;
	}
	fTile = gop == 1;
	/* rate control: VBR at the configured bit rate for a movie, off with a fixed QP for stills */
	fBitrate = c->bitrate >= 16000 && c->bitrate <= 200000000 ? c->bitrate : 0;
	bool vbr = s_venc_rc == 1 ? false : s_venc_rc == 2 ? true : !fTile && fBitrate != 0;
	if (!vbr) {
		fBitrate = 0;
	} else if (fBitrate == 0) {
		fBitrate = MAX(fW * fH * 4, 64000u);    /* (forced VBR and no usable field) */
	}
	bool fixok = c->fixqp >= 10 && c->fixqp <= 51, iniok = c->qpi >= 10 && c->qpi <= 51;
	fQp = MIN(s_venc_qp, 51u);
	if ((s_venc_qs == 0 || s_venc_qs == 3) && fixok) {
		fQp = c->fixqp;
		qsrc = "the fixed-QP field";
	} else if ((s_venc_qs == 0 || s_venc_qs == 2) && iniok) {
		fQp = c->qpi;
		qsrc = "the initial-QP field";
	}
	fFlags = (fTile ? LV_VENC_ALLINTRA : 0u) | gop << 16;
	if (vbr) {
		(void)snprintf(rc, sizeof(rc), "vbr %u bit/s", fBitrate);
	} else {
		(void)snprintf(rc, sizeof(rc), "rc off qp %u (%s)", fQp, qsrc);
	}
	if (fTile) {
		(void)snprintf(key, sizeof(key), "idr-only");
	} else {
		(void)snprintf(key, sizeof(key), "a key frame every %u (%s)", gop, gsrc);
	}
	/* what the completions write into: the mailbox and the parameter-set surface now, the coded buffers as used */
	memcpy(fCoded, hdr + 0x148, sizeof(fCoded));
	memcpy(fHdrs, hdr + 0x198, sizeof(fHdrs));
	fPsId = ave_u32(hdr, 0x9c);
	fMbS = sweet_surface_copy(fMailbox);
	fPsS = sweet_surface_copy(fPsId);
	fMbVa = fMbS != NULL && fMbS->allocSize >= AVE_SLOTS * AVE_SLOT ? (uint8_t *)fMbS->kernelAddress() : NULL;
	fPsVa = fPsS != NULL && fPsS->allocSize >= AVE_PSMAX ? (uint8_t *)fPsS->kernelAddress() : NULL;
	uint32_t planes = 0;
	for (uint32_t i = 0; i < AVE_PLANES; i++) {
		planes += fCoded[i] != 0 && fHdrs[i] != 0 ? 1 : 0;
	}
	if (fMbVa == NULL || fPsVa == NULL || planes == 0) {
		LOG("client %u init: mailbox surface %u %s, parameter-set surface %u %s, %u coded buffers: init fails", fClient,
		    fMailbox, fMbVa != NULL ? "ok" : "MISSING", fPsId, fPsVa != NULL ? "ok" : "MISSING", planes);
		sessionEnd(true, "init failed");
		return kIOReturnBadArgument;
	}
	fNext = fTag = fSeen = fFrames = fDone = fDropped = fPadded = fSaid = 0;
	fBytes = fUs = fPts0 = fPtsLast = 0;
	fPsLen = fPsMask = 0;
	fPsOut = false;
	fEnc = lv_venc_open(fHevc ? LV_VENC_HEVC : LV_VENC_H264, fW, fH, fFps, fBitrate, fQp, fFlags);
	if (fEnc == NULL) {
		LOG("client %u init: %s %ux%u %s %s, %u fps: Venus REFUSED the session (its lines are above): init fails",
		    fClient, fHevc ? "HEVC" : "H.264", fW, fH, rc, key, fFps);
		sessionEnd(true, "init failed");
		return kIOReturnNoResources;
	}
	LOG("client %u init: %s %ux%u %s %s, %u fps%s -> Venus session open in %u us, %u coded buffers", fClient,
	    fHevc ? "HEVC" : "H.264", fW, fH, rc, key, fFps, fpsok ? "" : " (none configured)", ave_us(t0), planes);
	return kIOReturnSuccess;
}

/*
 * The Venus session ends (fSubmit held). Frames still in it complete inside lv_venc_close: as aborted when the
 * client stops or goes (abort), as dropped frames when Venus lost them.
 */
void
AppleAVE2UserClient::sessionEnd(bool abort, const char *why)
{
	if (fEnc != NULL) {
		fClosing = abort;
		lv_venc_close(fEnc);
		fEnc = NULL;
		fClosing = false;
		/* (nothing is left in flight after a close; a frame Venus never knew of must not hold sel 6) */
		IOLockLock(fLock);
		uint32_t stuck = 0;
		for (uint32_t i = 0; i < AVE_SLOTS; i++) {
			stuck += fFly[i].busy ? 1 : 0;
			fFly[i].busy = false;
		}
		fInflight = 0;
		IOLockWakeup(fLock, &fInflight, false);
		IOLockUnlock(fLock);
		LOG("client %u: ENC session ended (%s): %u frames, %u done, %u dropped, %llu bytes, %u us per frame, %u padded,"
		    " parameter sets %u bytes%s", fClient, why, fFrames, fDone, fDropped, fBytes,
		    fDone != 0 ? (uint32_t)(fUs / fDone) : 0, fPadded, fPsLen, stuck != 0 ? ", FRAMES LEFT WITHOUT AN ANSWER" : "");
	}
	for (uint32_t i = 0; i < AVE_PLANES; i++) {
		OSSafeReleaseNULL(fCodedS[i]);
		OSSafeReleaseNULL(fHdrS[i]);
	}
	OSSafeReleaseNULL(fPsS);
	OSSafeReleaseNULL(fMbS);
	fPsVa = fMbVa = NULL;
	if (fPad != NULL) {
		IOFreeData(fPad, fPadSize);
		fPad = NULL;
		fPadSize = 0;
	}
}

/*
 * sel 7: one picture to Venus. Everything that can go wrong before Venus has the picture is this call's result;
 * afterwards the frame always completes (frameDone).
 */
IOReturn
AppleAVE2UserClient::encode(uint32_t seq, uint32_t fno, const uint8_t *s, bool say)
{
	uint64_t t0 = mach_absolute_time(), pts = 0;
	uint32_t id = ave_u32(s, 0x9c), force = ave_u32(s, 0x710), tx = ave_u32(s, 0xa44), ty = ave_u32(s, 0xa48);
	uint32_t f = 0, sw, sh, sch, cw, pn = AVE_PLANES, alt = AVE_PLANES, busy = 0, before, ybpr, uvbpr, copyus, callus;
	const struct sweet_surface_plane *p0, *p1;
	const uint8_t *base, *y, *uv;
	const char *how = "", *path = "as it lies";
	struct ave_fly *fl = &fFly[seq % AVE_SLOTS];
	SweetSurface *in = NULL;
	IOReturn r = kIOReturnSuccess;
	bool window, key;
	uint64_t t1;

	IOLockLock(fSubmit);
	bool loud = say || fSaid < 12;          /* refusals are always worth a line, but not one per frame for ever */
	if (fEnc == NULL) {
		if (loud) {
			LOG("client %u frame %u seq %u: no Venus session (no init, or the session has ended)", fClient, fno, seq);
		}
		r = kIOReturnNotReady;
		goto out;
	}
	say = say || fTag < s_venc_log;
	in = sweet_surface_copy(id);
	f = in != NULL ? in->pixelFormat : 0;
	if (in == NULL || in->planeCount < 2 || (f != 0x34323066 && f != 0x34323076)) {         /* '420f' '420v' */
		if (loud) {
			LOG("client %u frame %u seq %u: input surface %u %s", fClient, fno, seq, id,
			    in == NULL ? "not found" : "is not 8-bit 4:2:0 in two planes: refused");
		}
		r = in == NULL ? kIOReturnBadArgument : kIOReturnUnsupported;
		goto out;
	}
	p0 = &in->planes[0];
	p1 = &in->planes[1];
	sw = in->width;
	sh = in->height;
	sch = p1->height != 0 ? p1->height : (sh + 1) / 2;
	cw = (sw + 1) & ~1u;
	base = ave_view(in, &how);
	if (base == NULL || sw == 0 || sh == 0 || p0->bytesPerRow < sw || p1->bytesPerRow < cw ||
	    (uint64_t)p0->offset + (uint64_t)(sh - 1) * p0->bytesPerRow + sw > in->allocSize ||
	    (uint64_t)p1->offset + (uint64_t)(sch - 1) * p1->bytesPerRow + cw > in->allocSize) {
		if (loud) {
			LOG("client %u frame %u seq %u: input surface %u: %ux%u with planes at %u (%u a row) and %u (%u a row,"
			    " %u rows) is not inside its %u bytes: refused", fClient, fno, seq, id, sw, sh, p0->offset,
			    p0->bytesPerRow, p1->offset, p1->bytesPerRow, sch, in->allocSize);
		}
		r = kIOReturnBadArgument;
		goto out;
	}
	/*
	 * a tile offset counts when it can be one: inside a surface bigger than the session, on even pixels. The
	 * slot's fields are only written when the bundle takes its tiles out of one big surface.
	 */
	window = (tx != 0 || ty != 0) && ((tx | ty) & 1) == 0 && tx < sw && ty < sh && (sw > fW || sh > fH);
	if (!window) {
		if ((tx != 0 || ty != 0) && say) {
			LOG("  tile offset %u,%u is not one for a %ux%u surface and a %ux%u session: not used", tx, ty, sw, sh, fW, fH);
		}
		tx = ty = 0;
	}
	/*
	 * the configuration has the coded size (1088 lines for 1080), the picture has the visible one: before the
	 * first frame the session is opened again at the picture's size, and Venus writes the cropping
	 */
	if (fTag == 0 && s_venc_fit != 0 && !window && (sw != fW || sh != fH) && sw <= fW && sh <= fH && fW - sw < 16 &&
	    fH - sh < 16 && ((sw | sh) & 1) == 0 && sw >= 64 && sh >= 64) {
		uint64_t tr = mach_absolute_time();
		lv_venc_close(fEnc);
		fEnc = lv_venc_open(fHevc ? LV_VENC_HEVC : LV_VENC_H264, sw, sh, fFps, fBitrate, fQp, fFlags);
		LOG("client %u: the pictures are %ux%u, the configuration said %ux%u: Venus session opened again at the"
		    " pictures' size%s, %u us", fClient, sw, sh, fW, fH, fEnc != NULL ? "" : ": REFUSED", ave_us(tr));
		if (fEnc == NULL) {
			r = kIOReturnNoResources;
			goto out;
		}
		fW = sw;
		fH = sh;
	}
	if (sw - tx >= fW && sh - ty >= fH && ty / 2 + (fH + 1) / 2 <= sch) {
		y = base + p0->offset + (size_t)ty * p0->bytesPerRow + tx;
		uv = base + p1->offset + (size_t)(ty / 2) * p1->bytesPerRow + tx;
		ybpr = p0->bytesPerRow;
		uvbpr = p1->bytesPerRow;
		ave_fresh(y, ybpr, fH, fW);
		ave_fresh(uv, uvbpr, (fH + 1) / 2, fW);
	} else {
		uint32_t need = fW * fH + fW * ((fH + 1) / 2);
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
		ave_pad(fPad, fW, fH, base + p0->offset, p0->bytesPerRow, base + p1->offset, p1->bytesPerRow, sw, sh, sch, tx, ty);
		y = fPad;
		uv = fPad + fW * fH;
		ybpr = uvbpr = fW;
		path = "padded";
		fPadded++;
	}
	/*
	 * the coded buffer of this frame: the next one that no frame of ours is using and whose header the bundle
	 * has cleared again (it zeroes a header when it has taken the frame)
	 */
	IOLockLock(fLock);
	for (uint32_t i = 0; i < AVE_SLOTS; i++) {
		busy |= fFly[i].busy ? 1u << fFly[i].plane : 0u;
	}
	IOLockUnlock(fLock);
	for (uint32_t k = 0; k < AVE_PLANES && pn == AVE_PLANES; k++) {
		uint32_t c = (fNext + k) % AVE_PLANES;
		if (fCoded[c] == 0 || fHdrs[c] == 0 || (busy & (1u << c)) != 0) {
			continue;
		}
		if (fCodedS[c] == NULL) {
			fCodedS[c] = sweet_surface_copy(fCoded[c]);
		}
		if (fHdrS[c] == NULL) {
			fHdrS[c] = sweet_surface_copy(fHdrs[c]);
		}
		uint8_t *hv = fHdrS[c] != NULL && fHdrS[c]->allocSize >= AVE_HDR_MIN ? (uint8_t *)fHdrS[c]->kernelAddress() : NULL;
		if (hv == NULL || fCodedS[c] == NULL || fCodedS[c]->kernelAddress() == 0) {
			continue;
		}
		if (alt == AVE_PLANES) {
			alt = c;
		}
		sweet_dcache_flush((vm_offset_t)(hv + 0x180), 4);
		if (ave_u32(hv, 0x180) == 0) {
			pn = c;
		}
	}
	if (pn == AVE_PLANES && alt != AVE_PLANES) {
		pn = alt;
		if (loud) {
			LOG("client %u frame %u seq %u: no coded header is clear: coded buffer %u is used again", fClient, fno, seq, pn);
		}
	}
	if (pn == AVE_PLANES) {
		if (loud) {
			LOG("client %u frame %u seq %u: no coded buffer and header to write into: refused", fClient, fno, seq);
		}
		r = kIOReturnNoResources;
		goto out;
	}
	/* Venus's rate control wants times that go up: the frame's own, counted from the first; a still gets its number */
	if (fTile || !ave_pts_us(s, &pts)) {
		pts = (uint64_t)fTag * 1000000u / fFps;
	} else {
		if (fTag == 0) {
			fPts0 = pts;
		}
		pts = pts >= fPts0 ? pts - fPts0 : 0;
		if (fTag != 0 && pts <= fPtsLast) {
			pts = fPtsLast + 1000000u / fFps;
		}
	}
	key = fTile || force != 0;
	IOLockLock(fLock);
	if (fl->busy) {
		IOLockUnlock(fLock);
		if (loud) {
			LOG("client %u frame %u seq %u: the slot's last frame (%u) is still in Venus: refused", fClient, fno, seq, fl->fno);
		}
		r = kIOReturnBusy;
		goto out;
	}
	fl->uc = this;
	fl->say = say;
	fl->seq = seq;
	fl->fno = fno;
	fl->tag = fTag;
	fl->plane = pn;
	fl->t0 = t0;
	fl->slot = fMbVa + (seq % AVE_SLOTS) * AVE_SLOT;
	fl->codedS = fCodedS[pn];
	fl->hdrS = fHdrS[pn];
	fl->coded = (uint8_t *)fCodedS[pn]->kernelAddress();
	fl->hdr = (uint8_t *)fHdrS[pn]->kernelAddress();
	fl->codedsize = fCodedS[pn]->allocSize;
	fl->busy = true;
	before = fInflight++;
	IOLockUnlock(fLock);
	/* the copy into Venus's layout happens in here (after the wait for its input buffer): the surface is free after */
	t1 = mach_absolute_time();
	r = lv_venc_frame(fEnc, y, ybpr, uv, uvbpr, pts, key, ave_done, fl);
	callus = ave_us(t1);
	if (r != kIOReturnSuccess) {
		IOLockLock(fLock);
		fl->busy = false;
		fInflight--;
		IOLockWakeup(fLock, &fInflight, false);
		IOLockUnlock(fLock);
		if (loud) {
			LOG("client %u frame %u seq %u: Venus did not take the picture: %#x after %u us", fClient, fno, seq, r, callus);
		}
		goto out;
	}
	/* (fl may be done already: not touched from here on) */
	copyus = lv_venc_copy_us(fEnc);
	fNext = (pn + 1) % AVE_PLANES;
	fPtsLast = pts;
	fFrames++;
	if (say) {
		LOG("client %u frame %u seq %u: surface %u -> Venus tag %u (%s, %s, window %u,%u %ux%u of %ux%u, key %u,"
		    " %llu us; copy %u us, call %u us with %u in flight, %u us since sel 7), coded %u", fClient, fno, seq, id,
		    fTag, how, path, tx, ty, fW, fH, sw, sh, key, pts, copyus, callus, before, ave_us(t0), pn);
	}
	fTag++;
out:
	if (r != kIOReturnSuccess) {
		fSaid++;
	}
	OSSafeReleaseNULL(in);
	IOLockUnlock(fSubmit);
	return r;
}

/* a parameter set of the session: the first of its kind is kept, with a 4-byte start code (Venus's lock held) */
void
AppleAVE2UserClient::keepParams(const uint8_t *nal, uint32_t n, uint32_t bit)
{
	static const uint8_t sc[4] = { 0, 0, 0, 1 };
	if ((fPsMask & bit) != 0 || fPsLen + 4 + n > AVE_PSMAX) {
		return;
	}
	memcpy(fPs + fPsLen, sc, 4);
	memcpy(fPs + fPsLen + 4, nal, n);
	fPsLen += 4 + n;
	fPsMask |= bit;
}

/*
 * Venus is done with a frame (its pump thread, its lock held; or inside lv_venc_close). What the bundle reads:
 *  - coded buffer [plane]: the slice NAL units back to back from offset 0, each behind 00 00 00 01 (the bundle
 *    checks those four bytes and turns them into the unit's length);
 *  - coded header [plane]: +0x180 + i * 0x220 the size of unit i with its start code, 0 ends the list;
 *    +0x98 the size of the parameter sets in bits;
 *  - parameter-set surface: VPS, SPS, PPS (H.264: SPS, PPS) with 4-byte start codes, read at the first frame;
 *  - the slot: +0x1bc client, +0x1c0 plane, +0x5350 parameter-set bits, +0x5c4c frame type (0 I, 1 P, 2 B,
 *    3 IDR, 4 dropped), +0x5d78 the NAL unit type of the picture.
 * A frame without bytes is "dropped" with result 0: an error result would leave the bundle's caller waiting.
 */
void
AppleAVE2UserClient::frameDone(struct ave_fly *f, uint32_t kind, const uint8_t *bits, uint32_t len)
{
	static const uint8_t sc[4] = { 0, 0, 0, 1 };
	uint32_t need = fHevc ? 7u : 3u, type = AVE_DROPPED, nal = 0, total = 0, nsl = 0, other = 0, pos = 0, st = 0, n = 0;
	uint32_t sizes[AVE_SLICES];
	bool over = false, pic = kind >= LV_VENC_IDR && kind <= LV_VENC_B && bits != NULL;

	while ((pic || kind == LV_VENC_PARAMS) && bits != NULL && ave_nal(bits, len, &pos, &st, &n)) {
		if (n == 0) {
			continue;
		}
		uint32_t t = fHevc ? (bits[st] >> 1) & 0x3fu : bits[st] & 0x1fu;
		uint32_t bit = fHevc ? (t == 32 ? 1u : t == 33 ? 2u : t == 34 ? 4u : 0u) : (t == 7 ? 1u : t == 8 ? 2u : 0u);
		if (bit != 0) {
			keepParams(bits + st, n, bit);
		} else if (pic && (fHevc ? t < 32 : t >= 1 && t <= 5)) {
			if (nsl >= AVE_SLICES || n > f->codedsize || total + 4 > f->codedsize - n) {
				over = true;
				break;
			}
			memcpy(f->coded + total, sc, 4);
			memcpy(f->coded + total + 4, bits + st, n);
			if (nsl == 0) {
				nal = t;
			}
			sizes[nsl++] = n + 4;
			total += n + 4;
		} else {
			other++;                        /* access unit delimiter, SEI, filler: the bundle writes its own */
		}
	}
	if (kind == LV_VENC_PARAMS) {
		return;                                 /* (a buffer of parameter sets alone; its frame follows) */
	}
	if (pic && nsl != 0 && !over && fPsMask == need) {
		type = kind == LV_VENC_IDR ? 3 : kind == LV_VENC_I ? 0 : kind == LV_VENC_P ? 1 : 2;
	}
	IOReturn result = type == AVE_DROPPED && fClosing ? kIOReturnAborted : kIOReturnSuccess;
	uint32_t psbits = fPsLen * 8, us = ave_us(f->t0), zeroes = 0;
	while (pic && zeroes < len && bits[len - 1 - zeroes] == 0) {
		zeroes++;                               /* (for the log: how Venus fills its buffer up) */
	}
	if (type != AVE_DROPPED) {
		if (!fPsOut) {
			memcpy(fPsVa, fPs, fPsLen);
			sweet_dcache_flush((vm_offset_t)fPsVa, fPsLen);
			sweet_surface_touch(fPsS);
			fPsOut = true;
		}
		sweet_dcache_flush((vm_offset_t)f->coded, total);
		for (uint32_t i = 0; i < nsl; i++) {
			ave_p32(f->hdr, 0x180 + i * 0x220, sizes[i]);
		}
		ave_p32(f->hdr, 0x180 + nsl * 0x220, 0);
		ave_p32(f->hdr, 0x98, psbits);
		sweet_surface_touch(f->codedS);
		sweet_surface_touch(f->hdrS);
		fBytes += total;
	} else {
		fDropped++;
	}
	if (result == kIOReturnSuccess) {
		ave_p32(f->slot, 0x1bc, fClient);
		ave_p32(f->slot, 0x1c0, f->plane);
		ave_p32(f->slot, 0x5350, psbits);
		ave_p32(f->slot, 0x5c4c, type);
		ave_p32(f->slot, 0x5d78, nal);
	}
	fDone++;
	fUs += us;
	if (f->say || (type == AVE_DROPPED && fDropped <= 12)) {
		LOG("client %u frame %u seq %u done: type %u nal %u bytes %u in coded %u (%u slice%s), parameter sets %u bytes,"
		    " %u us (Venus tag %u kind %u, %u bytes with %u zeroes at the end, %u other NAL units)%s", fClient, f->fno,
		    f->seq, type, nal, total, f->plane, nsl, nsl == 1 ? "" : "s", fPsLen, us, f->tag, kind, len, zeroes,
		    other, type != AVE_DROPPED ? "" : result != kIOReturnSuccess ? ": ABORTED (the session ends)" : over ?
		    ": DROPPED, the coded buffer is too small" : pic && nsl != 0 ? ": DROPPED, NO PARAMETER SETS came" :
		    pic ? ": DROPPED, no slice in Venus's buffer" : ": DROPPED by Venus");
	}
	/*
	 * the frame leaves the table and its completion goes out under one lock: sel 6 answers only after the last
	 * frame's completion, and a new frame in this slot finds it free
	 */
	IOLockLock(fLock);
	f->busy = false;
	if (fInflight != 0) {
		fInflight--;
	}
	complete(f->seq, result);
	IOLockWakeup(fLock, &fInflight, false);
	IOLockUnlock(fLock);
}

'''

sub('''IOReturn
AppleAVE2UserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
''', CODE + '''IOReturn
AppleAVE2UserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
''')

# sel 3 / sel 4: the configuration in the log (step 0), the Venus session at init (step 2)
sub('''			ave_surface_line("slices 0", ave_u32(hdr, 0x1e8));
		}
		/* the slot of this command (pre-init 0x4568, init 0x4567) answered through the completion port */
''', '''			ave_surface_line("slices 0", ave_u32(hdr, 0x1e8));
		}
		/*
		 * lavender (mk_avesess.py): the configuration a session is planned from; in the log at every init (it
		 * comes with the first frame, when the call budget may be spent) and at the pre-inits inside the budget
		 */
		struct ave_cfg cfg;
		ave_cfg_read(args, &cfg, say || (selector == 4 && s_venc != 0));
		if (selector == 4 && s_venc != 0) {
			IOLockLock(fSubmit);
			IOReturn er = sessionOpen(&cfg, hdr);
			IOLockUnlock(fSubmit);
			if (er != kIOReturnSuccess) {
				return er;              /* no completion: the bundle takes the call's result */
			}
		}
		/* the slot of this command (pre-init 0x4568, init 0x4567) answered through the completion port */
''')

sub('''		SweetSurface *mb;
		uint8_t *s = slot(seq, &mb);
		if (s != NULL) {
			if (say) {
				LOG("  encode: seq %u frame %u: slot valid %u seq %u cmd %#x frame %u input %u", seq, fno, s[0],
				    ave_u32(s, 4), ave_u32(s, 0x30), ave_u32(s, 0x34), ave_u32(s, 0x9c));
				ave_surface_line("input", ave_u32(s, 0x9c));
			}
			mb->release();
		}
		return kIOReturnUnsupported;            /* (stage 1: no encoder yet) */
	}
''', '''		SweetSurface *mb;
		uint8_t *s = slot(seq, &mb);
		IOReturn er = kIOReturnUnsupported;     /* (lv_venc=0, stage 1: no encoder) */
		if (s != NULL) {
			/* lavender (mk_avesess.py): the first frames of every client in full, whatever the call budget */
			if (say || fSeen < 3) {
				LOG("  encode: seq %u frame %u: slot valid %u seq %u cmd %#x frame %u input %u", seq, fno, s[0],
				    ave_u32(s, 4), ave_u32(s, 0x30), ave_u32(s, 0x34), ave_u32(s, 0x9c));
				ave_surface_line("input", ave_u32(s, 0x9c));
				ave_input_lines(ave_u32(s, 0x9c));
				ave_frame_line(s);
			}
			fSeen++;
			if (s_venc != 0) {
				er = encode(seq, fno, s, say);
			}
			mb->release();
		} else if (s_venc != 0) {
			er = kIOReturnBadArgument;
		}
		return er;
	}
''')

sub('''		static const uint32_t cmds[9] = { 0, 0, 0, 0, 0, 0x456b, 0x456a, 0, 0x456c };
		SweetSurface *mb;
''', '''		static const uint32_t cmds[9] = { 0, 0, 0, 0, 0, 0x456b, 0x456a, 0, 0x456c };
		/*
		 * lavender (mk_avesess.py): "complete frames" is answered when no frame is in Venus: the caller waits
		 * for this completion anyway, so the call itself waits. Frames Venus does not give back in time are
		 * lost with their session: they complete as dropped, and the next encode call fails at once.
		 */
		if (selector == 6 && s_venc != 0) {
			uint64_t tw = mach_absolute_time();
			uint32_t left = waitIdle(s_venc_wait);
			if (left != 0) {
				LOG("client %u: complete frames: %u still in Venus after %u ms: the session ends", fClient, left,
				    s_venc_wait);
				IOLockLock(fSubmit);
				sessionEnd(false, "frames lost in Venus");
				IOLockUnlock(fSubmit);
			} else if (say) {
				LOG("  complete frames: none in Venus after %u us", ave_us(tw));
			}
		}
		if (selector == 5) {
			IOLockLock(fSubmit);
			sessionEnd(true, "stop");
			IOLockUnlock(fSubmit);
		}
		SweetSurface *mb;
''')

sub('''	default:
		return kIOReturnSuccess;
	}
}
''', '''	case 1:
		/* lavender (mk_avesess.py): delete; a session that was not stopped ends here */
		IOLockLock(fSubmit);
		sessionEnd(true, "delete");
		IOLockUnlock(fSubmit);
		return kIOReturnSuccess;
	default:
		return kIOReturnSuccess;
	}
}
''')

sub('''	PE_parse_boot_argn("lv_ave_log", &s_ave_log, sizeof(s_ave_log));
''', '''	PE_parse_boot_argn("lv_ave_log", &s_ave_log, sizeof(s_ave_log));
	/* lavender (mk_avesess.py) */
	PE_parse_boot_argn("lv_venc", &s_venc, sizeof(s_venc));
	PE_parse_boot_argn("lv_venc_qp", &s_venc_qp, sizeof(s_venc_qp));
	PE_parse_boot_argn("lv_venc_qs", &s_venc_qs, sizeof(s_venc_qs));
	PE_parse_boot_argn("lv_venc_rc", &s_venc_rc, sizeof(s_venc_rc));
	PE_parse_boot_argn("lv_venc_gop", &s_venc_gop, sizeof(s_venc_gop));
	PE_parse_boot_argn("lv_venc_fit", &s_venc_fit, sizeof(s_venc_fit));
	PE_parse_boot_argn("lv_venc_wait", &s_venc_wait, sizeof(s_venc_wait));
	PE_parse_boot_argn("lv_venc_log", &s_venc_log, sizeof(s_venc_log));
''')

sub('''	LOG("AppleAVE2Driver published (stage 1: set-up answered, frames refused)");
''', '''	LOG("AppleAVE2Driver published (%s)", s_venc != 0 ? "stage 2: frames go to the Venus encoder" :
	    "lv_venc=0, stage 1: set-up answered, frames refused");
''')

store('LavenderAve.cpp', s)
print('mk_avesess: ok')
