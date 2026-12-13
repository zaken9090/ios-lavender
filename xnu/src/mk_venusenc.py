r"""lavender: Venus encoder sessions and a kernel test encode (patch 1413).

The camera's HEIC photos and HEVC movies go VideoToolbox -> AppleVideoEncoder.bundle -> AppleAVE2Driver. Our
AppleAVE2Driver (mk_ave.py) answers the calls but encodes nothing. The SDM660 has the encoder in the same Venus
core that already decodes for AppleD5500 (mk_venus4.py), so the second stage puts a Venus encode session behind
AppleAVE2Driver. This patch is the first step of that: the session itself, proven without iOS.

What it adds to LavenderVenus.cpp:
  - encoder sessions next to the decoder's: own cookie range (0x4c5602xx), own message handler. An encoder's
    FBD is the compressed form (other field offsets than the decoder's picture FBD), so it must not reach
    d5_msg. Built on what the decoder has: the command queue, the pump thread and its interrupt, the buffers
    of the IOMMU window. With no encoder session nothing of the decoder's path changes (one more cookie test
    per message).
  - lv_venc_open / lv_venc_frame / lv_venc_close for LavenderAve.cpp (not called from there yet): pictures go
    in as NV12 planes with their strides (copied into Venus's layout), access units come back through a
    completion in the pump thread: Annex-B bytes, length, kind (parameter sets, IDR, I, P, B, dropped, failed).
  - a test encode, as stage 2 of the decoder had its test decode: synthetic pictures in, every buffer that
    comes out logged with its flags, picture type, NAL unit types and start-code length, the time per frame,
    one final "TEST ENCODE PASSED" or "TEST ENCODE FAILED: why". Every wait ends after a fixed time with
    "NO ANSWER to <command>", the session is aborted and ended, the boot goes on.

The firmware answers nothing to a property it accepts and sends a session error event for one it refuses, so
each property is followed by a short wait (lv_venc_propms); a refusal is logged with the property's id and the
session goes on (unsupported property / setting / buffer type are not fatal, as in Linux's venus driver).

Two things only a run can tell have both forms in the code:
  - how the bitstream buffers are announced (lv_venc_out): 0 = SET_BUFFERS one buffer per command with the
    {address, extradata address} pair, as Linux's venus does for an encoder's capture queue; 1 = not announced
    (FTB alone); 2 = SET_BUFFERS with the plain address; 3 = dynamic allocation mode for the output, FTB alone.
  - where the parameter sets come (lv_venc_hdr): 0 = the firmware's default, expected as a buffer of their own
    with the CODECCONFIG flag before the first frame; 1 = asked for with every key frame, in the frame's buffer.
    The session takes whichever comes.

boot-args (all read once Venus is up; the encoder needs the default lv_venus=7 with its IOMMU window):
  lv_venc_test=N   0 (default) no test; 1 = HEVC 512x512, 3 frames, rate control off, fixed QP, every frame a
                   key frame; 2 = the same at 320x240; 3 = HEVC 1440x1080, VBR 6 Mbit/s, 30 fps, P frames,
                   10 frames. Runs before AppleD5500 is published, so the test has Venus alone.
  lv_venc_qp=N     the fixed QP with rate control off (default 26)
  lv_venc_hdr=N    see above (default 0)
  lv_venc_out=N    see above (default 0)
  lv_venc_propms=N wait after each property for the firmware's objection, ms (default 5; 0 = none)
  lv_venc_log=N    FBDs logged per session (default 16)

Not here: a decode of the produced stream with a PSNR against the source. The test decoder (test_decode) is
built around its two fixed 128x128 streams and CRC tables; the check belongs to stage 2, where VideoToolbox
decodes what it encoded.

usage: python mk_venusenc.py XNU_TREE   (after mk_venusreconf.py and mk_venusirq.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderVenus.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub(''' * for VideoToolbox on Venus sessions.
 */
#include <IOKit/IOLib.h>''', ''' * for VideoToolbox on Venus sessions. Encoder sessions and their test (mk_venusenc.py, lv_venc_test).
 */
#include <IOKit/IOLib.h>''')

sub('''static bool d5_msg(const uint32_t *p, uint32_t dw);
static void sfr_log(void);''', '''static bool d5_msg(const uint32_t *p, uint32_t dw);
static bool ve_msg(const uint32_t *p, uint32_t dw);     /* mk_venusenc.py */
static void sfr_log(void);''')

# the encoder's messages never reach d5_msg or the generic log
sub('''			continue;                       /* an AppleD5500 session (mk_venus4.py) */
		}
''', '''			continue;                       /* an AppleD5500 session (mk_venus4.py) */
		}
		if (dw > 2 && (pkt[2] & ~0xfu) == 0x4c560200u && ve_msg(pkt, dw)) {
			continue;                       /* an encoder session (mk_venusenc.py) */
		}
''')

# the pump runs from here on: the encoder can be used, the test runs before AppleD5500 exists
sub('''	thread_set_thread_name(t, "lavender_venus_pump");
	thread_deallocate(t);
''', '''	thread_set_thread_name(t, "lavender_venus_pump");
	thread_deallocate(t);
	ve_start();                             /* mk_venusenc.py */
''')

ENC = r'''/* ---------------------------------------------------------------- encoder sessions (mk_venusenc.py) */

/*
 * The same core encodes. A session of type "encoder" takes NV12 pictures (ETB, the uncompressed form) and gives
 * Annex-B access units (FBD, the compressed form): the mirror image of a decoder session, so it has its own
 * cookies and message handler and shares the command queue, the pump and the window buffers.
 * AppleAVE2Driver (LavenderAve.cpp) will sit on lv_venc_open / lv_venc_frame / lv_venc_close; until then the
 * only caller is the test (lv_venc_test).
 */
#define VE_SID0             0x4c560200u         /* session cookies VE_SID0 + slot: apart from the decoder's */
#define VE_MAXS             2
#define VE_NIN              4                   /* pictures copied in and not yet given back */
#define VE_NOUT             16
#define VE_NINT             16
#define VE_TAGS             16                  /* frames in flight, by frame number % 16 */
#define VE_PSMAX            512                 /* VPS + SPS + PPS */

#define LV_VENC_H264        1
#define LV_VENC_HEVC        2
#define LV_VENC_ALLINTRA    0x1u                /* open flags: no P frames; bits 16..31: frames per key frame (0: fps) */
/* what a completion carries */
#define LV_VENC_PARAMS      0                   /* the parameter sets; comes before the frame they came ahead of */
#define LV_VENC_IDR         1
#define LV_VENC_I           2
#define LV_VENC_P           3
#define LV_VENC_B           4
#define LV_VENC_DROPPED     5                   /* the rate control skipped the picture: no bytes */
#define LV_VENC_FAILED      6

/* runs in the pump thread with the Venus lock held: no lv_venc_* call from it; bits are valid until it returns */
typedef void (*lv_venc_done_t)(void *ctx, uint32_t kind, const uint8_t *bits, uint32_t len, uint64_t pts);

extern "C" void *lv_venc_open(uint32_t codec, uint32_t w, uint32_t h, uint32_t fps, uint32_t bitrate, uint32_t qp,
    uint32_t flags);
extern "C" IOReturn lv_venc_frame(void *enc, const uint8_t *y, uint32_t ybpr, const uint8_t *uv, uint32_t uvbpr,
    uint64_t pts_us, bool key, lv_venc_done_t done, void *ctx);
extern "C" void lv_venc_close(void *enc);

struct vetag {
	bool busy;
	uint32_t n;                             /* the frame's number = its ETB's input tag */
	uint64_t pts, t;
	lv_venc_done_t done;
	void *ctx;
};

struct vesess {
	bool used, live, dead, stopping, hevc;
	uint32_t sid, w, h, fps;
	uint32_t ystride, ysc, uvsc, insize, outsize;
	struct d5buf in[VE_NIN], out[VE_NOUT], intl[VE_NINT];
	bool inbusy[VE_NIN];
	unsigned nin, nout, nintl;
	struct vetag tag[VE_TAGS];
	uint32_t want, herr;
	bool hit;
	const char *what;                       /* what was sent last without an answer of its own, and its id: */
	uint32_t prop;                          /* a session error event is the firmware's "no" to it */
	unsigned evts, rejects;
	struct vreq req[12];
	unsigned nreq;
	uint8_t ps[VE_PSMAX];                   /* the parameter sets of a CODECCONFIG buffer */
	uint32_t pslen;
	bool psnew;
	unsigned frames, ebds, fbds, done, errs, cfgs, logged, untagged, empty;
	uint32_t bytes, maxus;
	uint64_t enc_us;
};

static struct vesess ves[VE_MAXS];
static bool s_ve_ready;                         /* the pump runs */
static uint32_t s_ve_qp = 26, s_ve_hdr, s_ve_out, s_ve_propms = 5, s_ve_log = 16;

/*
 * a command with an answer (lock held). Nothing here may hold the boot or a camera thread for good: after 2 s
 * the command counts as lost and the session as unusable (its teardown aborts it).
 */
static bool
ve_cmd(struct vesess *e, const uint32_t *c, uint32_t want, const char *what)
{
	e->want = want;
	e->hit = false;
	e->herr = 0;
	if (!cmd_write(c)) {
		e->want = 0;
		return false;
	}
	bool got = d5_wait(&e->want, &e->hit, 2000);
	e->want = 0;
	if (!got) {
		LOG("t=%u ENC: NO ANSWER to %s (cmd rd %u wr %u)", ms(), what, qh(0)->read_idx, qh(0)->write_idx);
		sfr_log();
		e->dead = true;
		return false;
	}
	if (e->herr != 0) {
		LOG("t=%u ENC: %s failed: error %#x", ms(), what, e->herr);
		sfr_log();
		return false;
	}
	return true;
}

/* time for the firmware's objection to what was just sent: it says nothing when it agrees (lock held) */
static void
ve_objection(struct vesess *e, unsigned before)
{
	if (s_ve_propms != 0 && e->evts == before && !e->dead) {
		d5_nap(&e->evts, s_ve_propms);
	}
}

static void
ve_prop(struct vesess *e, uint32_t ptype, uint32_t a, uint32_t b, uint32_t c, uint32_t d, unsigned nargs)
{
	const uint32_t p[9] = { 20 + 4 * nargs, 0x11001, e->sid, 1, ptype, a, b, c, d };
	unsigned before = e->evts;
	e->what = "property";
	e->prop = ptype;
	if (cmd_write(p)) {
		ve_objection(e, before);
	}
}

static const struct vreq *
ve_req(const struct vesess *e, uint32_t type)
{
	for (unsigned i = 0; i < e->nreq; i++) {
		if (e->req[i].type == type) {
			return &e->req[i];
		}
	}
	return NULL;
}

/* an output buffer back to the firmware; not once the session stops (STOP hands every buffer back, empty) */
static void
ve_ftb(struct vesess *e, unsigned i)
{
	if (e->live && !e->dead && !e->stopping) {
		const uint32_t c[11] = { 44, 0x211005, e->sid, 0, 0, e->out[i].size, 0, i, e->out[i].iova, 0, 0 };
		cmd_write(c);
	}
}

/* the NAL units of an Annex-B buffer: the log's proof of what the firmware wrote, and the test's checks */
struct venal {
	unsigned n, sc3, sc4, vcl;
	uint32_t ps;                            /* bit 0 VPS, 1 SPS, 2 PPS (H.264 has no VPS: set with its SPS) */
	bool starts;                            /* the buffer begins with a start code */
	uint8_t type[12];
};

static void
ve_nals(const uint8_t *b, uint32_t len, bool hevc, struct venal *v)
{
	bzero(v, sizeof(*v));
	for (uint32_t i = 0; b != NULL && i + 3 < len; i++) {
		if (b[i] != 0 || b[i + 1] != 0 || b[i + 2] != 1) {
			continue;
		}
		bool four = i > 0 && b[i - 1] == 0;
		uint8_t type = (uint8_t)(hevc ? (b[i + 3] >> 1) & 0x3f : b[i + 3] & 0x1f);
		if (v->n == 0) {
			v->starts = i == (four ? 1u : 0u);
		}
		if (v->n < sizeof(v->type)) {
			v->type[v->n] = type;
		}
		v->n++;
		if (four) {
			v->sc4++;
		} else {
			v->sc3++;
		}
		if (hevc) {
			v->vcl += type < 32 ? 1 : 0;
			v->ps |= type == 32 ? 1u : type == 33 ? 2u : type == 34 ? 4u : 0u;
		} else {
			v->vcl += type >= 1 && type <= 5 ? 1 : 0;
			v->ps |= type == 7 ? 3u : type == 8 ? 4u : 0u;
		}
		i += 2;
	}
}

static void
ve_nal_text(const struct venal *v, char *text, size_t max)
{
	size_t k = 0;
	text[0] = 0;
	for (unsigned i = 0; i < v->n && i < sizeof(v->type) && k + 8 < max; i++) {
		k += (size_t)snprintf(text + k, max - k, " %u", v->type[i]);
	}
	if (v->n > sizeof(v->type) && k + 8 < max) {
		k += (size_t)snprintf(text + k, max - k, " ..");
	}
	if (v->n == 0 && k + 8 < max) {
		k += (size_t)snprintf(text + k, max - k, " none");
	}
	if (k + 44 < max) {
		(void)snprintf(text + k, max - k, ", start codes 3-byte x%u 4-byte x%u", v->sc3, v->sc4);
	}
}

/* the frame an FBD belongs to (lock held) */
static struct vetag *
ve_tag_of(struct vesess *e, uint32_t itag)
{
	struct vetag *t = &e->tag[itag % VE_TAGS], *old = NULL;
	if (t->busy && t->n == itag) {
		return t;
	}
	/* a firmware that does not hand the input tag through: without B frames the order in is the order out */
	for (unsigned i = 0; i < VE_TAGS; i++) {
		if (e->tag[i].busy && (old == NULL || e->tag[i].n < old->n)) {
			old = &e->tag[i];
		}
	}
	if (old != NULL && e->untagged++ == 0) {
		LOG("ENC: FBD input tag %u is no frame in flight: frames are matched in their order", itag);
	}
	return old;
}

/* FBD, compressed form: ts hi, ts lo, error, flags, mark x2, stats, offset, alloc, filled, input tag, output tag,
 * picture type, buffer, extradata (lock held) */
static void
ve_fbd(struct vesess *e, const uint32_t *p, uint32_t dw)
{
	if (dw < 17) {
		LOG("ENC: FBD of %u bytes is not the compressed form", p[0]);
		e->errs++;
		return;
	}
	uint32_t err = p[5], flags = p[6], off = p[10], filled = p[12], itag = p[13], pic = p[15];
	unsigned idx = e->nout;
	for (unsigned i = 0; i < e->nout; i++) {
		if (e->out[i].iova == p[16]) {
			idx = i;
		}
	}
	e->fbds++;
	if (idx >= e->nout) {
		LOG("ENC: FBD for an unknown buffer %#x (output tag %u, filled %u)", p[16], p[14], filled);
		e->errs++;
		return;
	}
	const struct d5buf *b = &e->out[idx];
	if (off > b->size || filled > b->size - off) {
		LOG("ENC: FBD offset %u + filled %u is beyond the buffer of %u", off, filled, b->size);
		e->errs++;
		off = filled = 0;
	}
	const uint8_t *bits = b->va + off;
	d5_flush(bits, filled);                 /* Venus wrote these pages, the cache holds their zeroes */
	bool log = e->logged < s_ve_log || err != 0;
	char text[112];
	text[0] = 0;
	if (log && filled != 0) {
		struct venal v;
		ve_nals(bits, filled, e->hevc, &v);
		ve_nal_text(&v, text, sizeof(text));
		e->logged++;
	}
	if ((flags & 0x80) != 0) {              /* CODECCONFIG: the parameter sets alone */
		e->cfgs++;
		e->pslen = MIN(filled, (uint32_t)VE_PSMAX);
		memcpy(e->ps, bits, e->pslen);
		e->psnew = e->pslen != 0;
		LOG("t=%u ENC FBD: flags %#x (CODECCONFIG) filled %u%s: NAL%s", ms(), flags, filled,
		    filled > VE_PSMAX ? " (TOO LONG: cut)" : "", text);
		ve_ftb(e, idx);
		return;
	}
	struct vetag *t = ve_tag_of(e, itag);
	if (t == NULL) {
		e->empty++;
		if (filled != 0) {
			LOG("t=%u ENC FBD: %u bytes with no frame in flight (tag %u, flags %#x, pic %#x): NAL%s", ms(), filled,
			    itag, flags, pic, text);
		}
		ve_ftb(e, idx);
		return;
	}
	uint32_t us = us_since(t->t), kind;
	if (err != 0) {
		kind = LV_VENC_FAILED;
		e->errs++;
	} else if (filled == 0 || (flags & 0x20000000u) != 0) {
		kind = LV_VENC_DROPPED;
	} else if ((pic & 0x8) != 0 || (flags & 0x20) != 0) {
		kind = LV_VENC_IDR;             /* HEVC key frames may come as "I" with the sync flag */
	} else {
		kind = (pic & 0x1) != 0 ? LV_VENC_I : (pic & 0x4) != 0 ? LV_VENC_B : LV_VENC_P;
	}
	if (log) {
		LOG("t=%u ENC FBD: frame %u pic %#x flags %#x filled %u%s%s: NAL%s, %u us", ms(), t->n, pic, flags, filled,
		    err != 0 ? " ERROR" : "", t->n != itag ? " (tag not echoed)" : "", text, us);
	}
	if (t->done != NULL) {
		if (e->psnew) {
			t->done(t->ctx, LV_VENC_PARAMS, e->ps, e->pslen, t->pts);
		}
		t->done(t->ctx, kind, bits, filled, t->pts);
	}
	e->psnew = false;
	t->busy = false;
	e->done++;
	e->bytes += filled;
	e->enc_us += us;
	e->maxus = MAX(e->maxus, us);
	ve_ftb(e, idx);
	IOLockWakeup(s_vlock, &e->done, false);
	IOLockWakeup(s_vlock, &e->inbusy, false);
}

/* messages of the encoder sessions (pump thread, lock held) */
static bool
ve_msg(const uint32_t *p, uint32_t dw)
{
	uint32_t k = p[2] - VE_SID0;
	if (k >= VE_MAXS || !ves[k].used) {
		LOG("ENC: message %#x for a gone session %#x", p[1], p[2]);
		return true;
	}
	struct vesess *e = &ves[k];
	switch (p[1]) {
	case 0x221007:                          /* EBD: error, offset, filled, input tag, buffer */
		e->ebds++;
		for (unsigned i = 0; dw > 7 && i < e->nin; i++) {
			if (e->in[i].iova == p[7]) {
				e->inbusy[i] = false;
			}
		}
		if (dw > 3 && p[3] != 0) {
			LOG("t=%u ENC: EBD error %#x (tag %u)", ms(), p[3], dw > 6 ? p[6] : 0);
			e->errs++;
		}
		IOLockWakeup(s_vlock, &e->inbusy, false);
		break;
	case 0x221008:
		ve_fbd(e, p, dw);
		break;
	case 0x221009:                          /* PROPERTY_INFO: buffer requirements */
		if (dw > 4 && p[4] == 0x202001) {
			e->nreq = 0;
			for (uint32_t i = 5; i + 8 <= dw && e->nreq < 12; i += 8) {
				memcpy(&e->req[e->nreq++], &p[i], sizeof(struct vreq));
			}
		}
		break;
	case 0x21001: {                         /* EVENT: id, data 1, data 2 */
		uint32_t ev = dw > 3 ? p[3] : 0, d1 = dw > 4 ? p[4] : 0, d2 = dw > 5 ? p[5] : 0;
		/*
		 * the firmware's "no" to a property or a buffer announcement is a session error event; unsupported
		 * property / setting / buffer type / scaling leave the session as it was (Linux: "non fatal session
		 * errors"), so the test can go on and show what else is refused
		 */
		bool soft = ev == 2 && (d1 == 0x1007 || d1 == 0x1008 || d1 == 0x1010 || d1 == 0x1012 || d1 == 0x1013);
		e->evts++;
		if (soft) {
			e->rejects++;
			LOG("t=%u ENC: %s %#x REJECTED (session error %#x, data %#x): going on", ms(),
			    e->what != NULL ? e->what : "command", e->prop, d1, d2);
		} else {
			LOG("t=%u ENC: EVENT %#x data %#x %#x (after %s %#x)", ms(), ev, d1, d2,
			    e->what != NULL ? e->what : "command", e->prop);
		}
		if (!soft && (ev == 1 || ev == 2)) {    /* sys / session error: nothing more comes from this session */
			e->dead = true;
			e->errs++;
			sfr_log();
			if (e->want != 0) {
				e->hit = true;
				e->herr = d1 != 0 ? d1 : ev;
				IOLockWakeup(s_vlock, &e->want, false);
			}
			IOLockWakeup(s_vlock, &e->done, false);
			IOLockWakeup(s_vlock, &e->inbusy, false);
		}
		IOLockWakeup(s_vlock, &e->evts, false);
		break;
	}
	default:
		break;
	}
	if (p[1] == e->want && e->want != 0) {
		e->hit = true;
		e->herr = p[1] == 0x221009 ? 0 : dw > 3 ? p[3] : 0;
		IOLockWakeup(s_vlock, &e->want, false);
	}
	return true;
}

/* end the Venus session, fail what is in flight, free the buffers (lock held) */
static void
ve_teardown(struct vesess *e)
{
	if (e->live) {
		const uint32_t stop[] = { 12, 0x211003, e->sid }, rel[] = { 12, 0x21100c, e->sid }, end[] = { 12, 0x10008, e->sid };
		const uint32_t quit[] = { 12, 0x210001, e->sid };
		e->stopping = true;
		bool clean = !e->dead && ve_cmd(e, stop, 0x221003, "STOP") && ve_cmd(e, rel, 0x22100a, "RELEASE_RESOURCES");
		if (!clean) {
			/* a session that erred or went silent still holds its buffers: abort makes it let go of them */
			(void)ve_cmd(e, quit, 0x220004, "SESSION_ABORT");
		}
		bool ended = ve_cmd(e, end, 0x20007, "SESSION_END");
		e->live = false;
		s_live--;
		LOG("t=%u ENC: session %s%s: %u frames in, %u out, %u EBDs, %u FBDs (%u parameter-set buffers, %u empty),"
		    " %u errors, %u rejected settings, %u bytes, %u us per frame (longest %u)", ms(),
		    clean ? "stopped" : "ABORTED", ended ? " and ended" : ", SESSION_END unanswered", e->frames, e->done, e->ebds,
		    e->fbds, e->cfgs, e->empty, e->errs, e->rejects, e->bytes,
		    e->done != 0 ? (unsigned)(e->enc_us / e->done) : 0, e->maxus);
	}
	for (unsigned i = 0; i < VE_TAGS; i++) {
		struct vetag *t = &e->tag[i];
		if (t->busy && t->done != NULL) {
			t->done(t->ctx, LV_VENC_FAILED, NULL, 0, t->pts);
		}
		t->busy = false;
	}
	for (unsigned i = 0; i < VE_NIN; i++) {
		d5_free(&e->in[i]);
		e->inbusy[i] = false;
	}
	for (unsigned i = 0; i < VE_NOUT; i++) {
		d5_free(&e->out[i]);
	}
	for (unsigned i = 0; i < VE_NINT; i++) {
		d5_free(&e->intl[i]);
	}
	e->nin = e->nout = e->nintl = 0;
	IOLockWakeup(s_vlock, &e->done, false);
}

/* the lowest HEVC level (main tier) that holds the picture and its rate, as HFI's bit (H.265 table A.8) */
static uint32_t
ve_hevc_level(uint32_t w, uint32_t h, uint32_t fps)
{
	static const struct { uint32_t ps, sr, bit; } lv[] = {
		{ 36864, 552960, 0x1 }, { 122880, 3686400, 0x2 }, { 245760, 7372800, 0x4 }, { 552960, 16588800, 0x8 },
		{ 983040, 33177600, 0x10 }, { 2228224, 66846720, 0x20 }, { 2228224, 133693440, 0x40 },
		{ 8912896, 267386880, 0x80 },
	};
	for (unsigned i = 0; i < sizeof(lv) / sizeof(lv[0]); i++) {
		if (w * h <= lv[i].ps && w * h * fps <= lv[i].sr) {
			return lv[i].bit;
		}
	}
	return 0x100;
}

/* session init to START (lock held); false: the caller tears down */
static bool
ve_bringup(struct vesess *e, uint32_t bitrate, uint32_t qp, uint32_t flags)
{
	static const uint32_t itypes[] = { 0x1000001, 0x1000005, 0x1000006, 4, 5 };
	const uint32_t init[] = { 20, 0x10007, e->sid, 1 /* encoder */, e->hevc ? 0x2000u : 0x2u };
	const uint32_t gp[] = { 20, 0x211009, e->sid, 1, 0x202001 };
	const uint32_t load[] = { 12, 0x211001, e->sid }, start[] = { 12, 0x211002, e->sid };
	uint32_t gop = (flags >> 16) != 0 ? flags >> 16 : e->fps;
	uint32_t pframes = (flags & LV_VENC_ALLINTRA) != 0 ? 0 : gop - 1;
	uint32_t picture = e->ystride * (e->ysc + e->uvsc), cin, ikb = 0;
	unsigned before;

	if (!ve_cmd(e, init, 0x20006, "SESSION_INIT")) {
		return false;
	}
	e->live = true;
	s_live++;
	LOG("t=%u ENC SESSION_INIT done (session %#x)", ms(), e->sid);
	if (s_ve_out == 3) {
		ve_prop(e, 0x201008, 2, 0x1000003, 0, 0, 2);    /* BUFFER_ALLOC_MODE: output dynamic */
	}
	ve_prop(e, 0x1001, 1, e->w, e->h, 0, 3);        /* FRAME_SIZE, input */
	ve_prop(e, 0x1001, 2, e->w, e->h, 0, 3);        /* FRAME_SIZE, output */
	ve_prop(e, 0x1003, 1, 0x2, 0, 0, 2);            /* UNCOMPRESSED_FORMAT_SELECT: input NV12 */
	ve_prop(e, 0x2001, 2, e->fps << 16, 0, 0, 2);   /* CONFIG_FRAME_RATE (Q16), output */
	if (e->hevc) {
		/* Main; H.264 stays at the firmware's profile and level until a client asks for it */
		ve_prop(e, 0x1005, 0x1, ve_hevc_level(e->w, e->h, e->fps), 0, 0, 2);    /* PROFILE_LEVEL_CURRENT */
	}
	ve_prop(e, 0x2006003, pframes, 0, 0, 0, 2);     /* CONFIG_VENC_INTRA_PERIOD: P frames, B frames */
	ve_prop(e, 0x2006002, 1, 0, 0, 0, 1);           /* CONFIG_VENC_IDR_PERIOD: every I frame an IDR */
	if (bitrate != 0) {
		ve_prop(e, 0x2005004, 0x1000003, 0, 0, 0, 1);   /* VENC_RATE_CONTROL: VBR, constant frame rate */
		ve_prop(e, 0x2006001, bitrate, 0, 0, 0, 2);     /* CONFIG_VENC_TARGET_BITRATE, layer 0 */
	} else {
		ve_prop(e, 0x2005004, 0x1000001, 0, 0, 0, 1);   /* VENC_RATE_CONTROL: off */
		ve_prop(e, 0x2005006, qp, qp, qp, 0, 4);        /* VENC_SESSION_QP: I, P, B, layer 0 */
	}
	if (s_ve_hdr != 0) {
		ve_prop(e, 0x2006008, 1, 0, 0, 0, 1);           /* CONFIG_VENC_SYNC_FRAME_SEQUENCE_HEADER */
	}
	if (e->dead) {
		return false;
	}
	if (!ve_cmd(e, gp, 0x221009, "GET buffer requirements") || e->nreq == 0) {
		LOG("ENC: no buffer requirements");
		return false;
	}
	for (unsigned i = 0; i < e->nreq; i++) {
		const struct vreq *r = &e->req[i];
		LOG("ENC: req type %#x size %#x region %#x hold %u min %u actual %u contig %u align %u", r->type, r->size,
		    r->region, r->hold, r->cmin, r->cactual, r->contig, r->align);
	}
	const struct vreq *rin = ve_req(e, 1), *rout = ve_req(e, 2);
	if (rin == NULL || rout == NULL || MAX(rout->cactual, rout->cmin) > VE_NOUT) {
		LOG("ENC: no input or output requirement, or more than %u outputs", VE_NOUT);
		return false;
	}
	/*
	 * the firmware is told the input count it asked for but only VE_NIN pictures are ever in flight: inputs are
	 * not announced, it sees them one ETB at a time
	 */
	cin = MAX(MAX(rin->cactual, rin->cmin), 1u);
	e->nin = MIN(cin, (uint32_t)VE_NIN);
	e->nout = MAX(MAX(rout->cactual, rout->cmin), 2u);
	e->insize = (MAX(rin->size, picture) + 0xfff) & ~0xfffu;
	e->outsize = (MAX(rout->size, 0x10000u) + 0xfff) & ~0xfffu;
	ve_prop(e, 0x201001, 1, cin, 0, 0, 2);          /* BUFFER_COUNT_ACTUAL, input */
	ve_prop(e, 0x201001, 2, e->nout, 0, 0, 2);      /* BUFFER_COUNT_ACTUAL, output */
	before = e->evts;
	for (unsigned k = 0; k < sizeof(itypes) / sizeof(itypes[0]); k++) {
		const struct vreq *r = ve_req(e, itypes[k]);
		if (r == NULL || r->size == 0) {
			continue;
		}
		for (uint32_t j = 0; j < MAX(r->cactual, 1u); j++) {
			if (e->nintl >= VE_NINT || !d5_alloc(&e->intl[e->nintl], r->size)) {
				LOG("ENC: no memory for internal buffer %#x (%#x bytes)", r->type, r->size);
				return false;
			}
			const struct d5buf *b = &e->intl[e->nintl++];
			const uint32_t sb[] = { 36, 0x11002, e->sid, r->type, b->size, 0, b->size, 1, b->iova };
			e->what = "SET_BUFFERS of type";
			e->prop = r->type;
			cmd_write(sb);
			ikb += b->size / 1024;
		}
	}
	ve_objection(e, before);
	for (unsigned i = 0; i < e->nin; i++) {
		if (!d5_alloc(&e->in[i], e->insize)) {
			LOG("ENC: no memory for input buffer %u (%#x bytes)", i, e->insize);
			return false;
		}
	}
	before = e->evts;
	for (unsigned i = 0; i < e->nout; i++) {
		if (!d5_alloc(&e->out[i], e->outsize)) {
			LOG("ENC: no memory for output buffer %u (%#x bytes)", i, e->outsize);
			return false;
		}
		const struct d5buf *b = &e->out[i];
		e->what = "SET_BUFFERS of type";
		e->prop = 2;
		if (s_ve_out == 0) {            /* one per command, {address, extradata address}: Linux's venus */
			const uint32_t sb[] = { 40, 0x11002, e->sid, 2, b->size, 0, b->size, 1, b->iova, 0 };
			cmd_write(sb);
		} else if (s_ve_out == 2) {     /* the plain address, as the internal buffers */
			const uint32_t sb[] = { 36, 0x11002, e->sid, 2, b->size, 0, b->size, 1, b->iova };
			cmd_write(sb);
		}
	}
	if (s_ve_out == 0 || s_ve_out == 2) {
		ve_objection(e, before);
	}
	LOG("t=%u ENC: %u inputs of %#x (Venus asked for %u), %u outputs of %#x (lv_venc_out=%u), internal %u KB,"
	    " %u rejected so far", ms(), e->nin, e->insize, cin, e->nout, e->outsize, s_ve_out, ikb, e->rejects);
	if (e->dead || !ve_cmd(e, load, 0x221001, "LOAD_RESOURCES") || !ve_cmd(e, start, 0x221002, "START")) {
		return false;
	}
	LOG("t=%u ENC LOAD/START done", ms());
	for (unsigned i = 0; i < e->nout; i++) {
		ve_ftb(e, i);
	}
	return true;
}

static struct vesess *
ve_open(uint32_t codec, uint32_t w, uint32_t h, uint32_t fps, uint32_t bitrate, uint32_t qp, uint32_t flags)
{
	struct vesess *e = NULL;
	if ((codec != LV_VENC_H264 && codec != LV_VENC_HEVC) || w < 64 || h < 64 || w > 4096 || h > 4096 ||
	    ((w | h) & 1) != 0 || fps == 0 || fps > 240 || qp > 51) {
		LOG("ENC: open refused: codec %u, %ux%u, %u fps, QP %u", codec, w, h, fps, qp);
		return NULL;
	}
	for (unsigned k = 0; k < VE_MAXS && e == NULL; k++) {
		if (!ves[k].used) {
			e = &ves[k];
			bzero(e, sizeof(*e));
			e->used = true;
			e->sid = VE_SID0 + k;
		}
	}
	if (e == NULL) {
		LOG("ENC: open refused: %u sessions are open", VE_MAXS);
		return NULL;
	}
	e->hevc = codec == LV_VENC_HEVC;
	e->w = w;
	e->h = h;
	e->fps = fps;
	e->ystride = (w + 127) & ~127u;         /* Venus's NV12: as the decoder's pictures */
	e->ysc = (h + 31) & ~31u;
	e->uvsc = (((h + 1) >> 1) + 15) & ~15u;
	LOG("t=%u ENC: open %s %ux%u, %u fps, %s %u, %s, picture stride %u, %u + %u lines", ms(), e->hevc ? "HEVC" : "H.264",
	    w, h, fps, bitrate != 0 ? "VBR bit/s" : "rate control off, QP", bitrate != 0 ? bitrate : qp,
	    (flags & LV_VENC_ALLINTRA) != 0 ? "every frame a key frame" : "P frames", e->ystride, e->ysc, e->uvsc);
	if (!ve_bringup(e, bitrate, qp, flags)) {
		LOG("t=%u ENC: open failed", ms());
		iommu_fault_log("ENC open");
		ve_teardown(e);
		e->used = false;
		return NULL;
	}
	return e;
}

/* a picture in: copied into a free input buffer in Venus's layout, queued (lock held) */
static IOReturn
ve_frame(struct vesess *e, const uint8_t *y, uint32_t ybpr, const uint8_t *uv, uint32_t uvbpr, uint64_t pts, bool key,
    lv_venc_done_t done, void *ctx)
{
	if (!e->live || e->dead || e->stopping || y == NULL || uv == NULL || ybpr < e->w || uvbpr < e->w) {
		return kIOReturnNotReady;
	}
	struct vetag *t = &e->tag[e->frames % VE_TAGS];
	unsigned i = e->nin;
	/* the firmware hands an input back (EBD) once it has read it: up to 2 s for that */
	for (unsigned n = 0; n < 20 && !e->dead; n++) {
		for (i = 0; i < e->nin && e->inbusy[i]; i++) {
		}
		if (i < e->nin && !t->busy) {
			break;
		}
		i = e->nin;
		d5_nap(&e->inbusy, 100);
	}
	if (e->dead) {
		return kIOReturnNotReady;
	}
	if (i >= e->nin) {
		LOG("t=%u ENC: NO ANSWER to ETB: no input buffer came back in 2000 ms (%u frames in, %u EBDs, %u FBDs)", ms(),
		    e->frames, e->ebds, e->fbds);
		sfr_log();
		return kIOReturnTimeout;
	}
	const struct d5buf *b = &e->in[i];
	uint8_t *c = b->va + e->ystride * e->ysc;
	for (uint32_t r = 0; r < e->h; r++) {
		memcpy(b->va + r * e->ystride, y + (size_t)r * ybpr, e->w);
	}
	for (uint32_t r = 0; r < (e->h + 1) / 2; r++) {
		memcpy(c + r * e->ystride, uv + (size_t)r * uvbpr, e->w);
	}
	d5_flush(b->va, e->ystride * (e->ysc + e->uvsc));
	if (key && e->frames != 0) {            /* the first frame is a key frame anyway */
		const uint32_t sync[] = { 20, 0x11001, e->sid, 1, 0x2006004 };       /* CONFIG_VENC_REQUEST_SYNC_FRAME */
		e->what = "property";
		e->prop = 0x2006004;
		cmd_write(sync);
	}
	/* ETB, uncompressed plane 0: view, ts hi, ts lo (microseconds), flags, mark x2, alloc, filled, offset, tag,
	 * buffer, extradata, data */
	const uint32_t etb[] = { 64, 0x211004, e->sid, 0, (uint32_t)(pts >> 32), (uint32_t)pts, 0, 0, 0, b->size,
		e->ystride * (e->ysc + e->uvsc), 0, e->frames, b->iova, 0, 0 };
	if (!cmd_write(etb)) {
		return kIOReturnNoSpace;
	}
	e->inbusy[i] = true;
	t->busy = true;
	t->n = e->frames++;
	t->pts = pts;
	t->t = mach_absolute_time();
	t->done = done;
	t->ctx = ctx;
	return kIOReturnSuccess;
}

static struct vesess *
ve_of(void *enc)
{
	for (unsigned k = 0; k < VE_MAXS; k++) {
		if (enc == &ves[k] && ves[k].used) {
			return &ves[k];
		}
	}
	return NULL;
}

/*
 * codec LV_VENC_H264 / LV_VENC_HEVC; bitrate 0: rate control off with the fixed qp, else VBR at bitrate (bit/s);
 * flags LV_VENC_ALLINTRA, bits 16..31 the key frame distance in frames. NULL when Venus refuses.
 */
extern "C" void *
lv_venc_open(uint32_t codec, uint32_t w, uint32_t h, uint32_t fps, uint32_t bitrate, uint32_t qp, uint32_t flags)
{
	if (!s_ve_ready) {
		LOG("ENC: Venus is not up (lv_venus below 7 or no IOMMU window)");
		return NULL;
	}
	IOLockLock(s_vlock);
	struct vesess *e = ve_open(codec, w, h, fps, bitrate, qp, flags);
	IOLockUnlock(s_vlock);
	return e;
}

/*
 * one NV12 picture (luma and chroma planes, their bytes per row), its time in microseconds; key asks for a key
 * frame. Returns when the picture is queued; done gets the parameter sets (once, before the first frame) and
 * the frame's bytes later, from the pump thread.
 */
extern "C" IOReturn
lv_venc_frame(void *enc, const uint8_t *y, uint32_t ybpr, const uint8_t *uv, uint32_t uvbpr, uint64_t pts_us, bool key,
    lv_venc_done_t done, void *ctx)
{
	if (!s_ve_ready) {
		return kIOReturnNotReady;
	}
	IOLockLock(s_vlock);
	struct vesess *e = ve_of(enc);
	IOReturn ret = e != NULL ? ve_frame(e, y, ybpr, uv, uvbpr, pts_us, key, done, ctx) : kIOReturnBadArgument;
	IOLockUnlock(s_vlock);
	return ret;
}

/* frames still in flight complete as LV_VENC_FAILED before this returns */
extern "C" void
lv_venc_close(void *enc)
{
	if (!s_ve_ready) {
		return;
	}
	IOLockLock(s_vlock);
	struct vesess *e = ve_of(enc);
	if (e != NULL) {
		ve_teardown(e);
		e->used = false;
	}
	IOLockUnlock(s_vlock);
}

/* ---- the test encode (lv_venc_test) */

struct vetest {
	unsigned frames, idr, intra, pfr, failed, dropped, broken, psbufs, bytes;
	uint32_t ps;                            /* parameter sets seen in any buffer */
	bool hevc, got, inband;
};

static void
ve_test_done(void *ctx, uint32_t kind, const uint8_t *bits, uint32_t len, uint64_t pts __unused)
{
	struct vetest *x = (struct vetest *)ctx;
	struct venal v;
	ve_nals(bits, len, x->hevc, &v);
	x->ps |= v.ps;
	if (kind == LV_VENC_PARAMS) {
		x->psbufs++;
		return;
	}
	x->frames++;
	x->got = true;
	if (kind == LV_VENC_FAILED) {
		x->failed++;
		return;
	}
	if (kind == LV_VENC_DROPPED) {
		x->dropped++;
		return;
	}
	x->bytes += len;
	x->idr += kind == LV_VENC_IDR ? 1 : 0;
	x->intra += kind == LV_VENC_I ? 1 : 0;
	x->pfr += kind == LV_VENC_P ? 1 : 0;
	x->broken += !v.starts || v.vcl == 0 ? 1 : 0;
	x->inband = x->inband || v.ps != 0;
}

/*
 * picture n, NV12 without padding: a diagonal gradient with a fine pattern on it (coefficients to code, not a
 * flat field the encoder skips) and a bright bar that moves a tenth of the width per frame (motion for the
 * P frames)
 */
static void
ve_test_picture(uint8_t *pic, uint32_t w, uint32_t h, unsigned n)
{
	uint32_t bw = w / 16, bx = (n * (w / 10)) % (w - bw);
	uint8_t *c = pic + w * h;
	for (uint32_t r = 0; r < h; r++) {
		uint8_t *row = pic + r * w;
		for (uint32_t x = 0; x < w; x++) {
			uint32_t v = 32 + (x + r) * 160 / (w + h) + (((x * 7) ^ (r * 13)) & 15);
			row[x] = (uint8_t)(x >= bx && x < bx + bw ? 235 : v);
		}
	}
	for (uint32_t r = 0; r < h / 2; r++) {
		for (uint32_t x = 0; x < w / 2; x++) {
			c[r * w + 2 * x] = (uint8_t)(64 + x * 128 / (w / 2));
			c[r * w + 2 * x + 1] = (uint8_t)(64 + r * 128 / (h / 2));
		}
	}
}

static void
ve_test(uint32_t which)
{
	static const struct { uint32_t w, h, fps, bitrate, flags; unsigned frames; } tests[3] = {
		{ 512, 512, 30, 0, LV_VENC_ALLINTRA, 3 },       /* a HEIC tile */
		{ 320, 240, 30, 0, LV_VENC_ALLINTRA, 3 },       /* a HEIC thumbnail */
		{ 1440, 1080, 30, 6000000, 0, 10 },             /* the camera's movie */
	};
	if (which < 1 || which > 3) {
		LOG("TEST ENCODE FAILED: lv_venc_test=%u is not 1, 2 or 3", which);
		return;
	}
	const uint32_t w = tests[which - 1].w, h = tests[which - 1].h, fps = tests[which - 1].fps;
	const uint32_t bitrate = tests[which - 1].bitrate, flags = tests[which - 1].flags, picsz = w * h * 3 / 2;
	const unsigned frames = tests[which - 1].frames;
	const bool intra = (flags & LV_VENC_ALLINTRA) != 0;
	const char *why = NULL;
	char whytext[112];
	struct vetest x;
	bzero(&x, sizeof(x));
	x.hevc = true;
	LOG("t=%u TEST ENCODE %u: HEVC %ux%u, %u frames, %s (lv_venc_hdr=%u lv_venc_out=%u lv_venc_propms=%u)", ms(), which,
	    w, h, frames, intra ? "rate control off, every frame a key frame" : "VBR, P frames", s_ve_hdr, s_ve_out,
	    s_ve_propms);
	uint64_t tstart = mach_absolute_time();
	uint8_t *pic = (uint8_t *)IOMallocData(picsz);
	struct vesess *e = pic != NULL ? (struct vesess *)lv_venc_open(LV_VENC_HEVC, w, h, fps, bitrate, s_ve_qp, flags) : NULL;
	if (e == NULL) {
		why = pic != NULL ? "the session did not open" : "no memory for the test picture";
	}
	for (unsigned n = 0; e != NULL && why == NULL && n < frames; n++) {
		ve_test_picture(pic, w, h, n);
		x.got = false;
		IOReturn r = lv_venc_frame(e, pic, w, pic + w * h, w, (uint64_t)n * 1000000 / fps, intra, ve_test_done, &x);
		if (r != kIOReturnSuccess) {
			(void)snprintf(whytext, sizeof(whytext), "frame %u was not taken (%#x)", n, r);
			why = whytext;
			break;
		}
		/* one picture at a time, so each frame's time is its own; an encoder that keeps a frame back until the
		 * next one comes gets the next one after a second */
		IOLockLock(s_vlock);
		if (!d5_wait(&e->done, &x.got, 1000) && !e->dead) {
			LOG("t=%u ENC: frame %u is not out after 1000 ms: the next picture goes in", ms(), n);
		}
		IOLockUnlock(s_vlock);
	}
	if (e != NULL && why == NULL) {
		IOLockLock(s_vlock);
		for (unsigned n = 0; n < 30 && x.frames < frames && !e->dead; n++) {
			d5_nap(&e->done, 100);
		}
		IOLockUnlock(s_vlock);
		if (x.frames < frames) {
			LOG("t=%u ENC: NO ANSWER to ETB: %u of %u frames came out", ms(), x.frames, frames);
			iommu_fault_log("ENC frames");
			sfr_log();
		}
	}
	/* counted before the close: it completes what is still in flight as failed */
	const unsigned out = x.frames;
	const char *where = x.psbufs == 0 ? "in the frames" : x.inband ? "in a buffer of their own and in the frames" :
	    "in a buffer of their own";
	unsigned rejects = 0;
	bool dead = false;
	if (e != NULL) {
		rejects = e->rejects;
		dead = e->dead;
		lv_venc_close(e);
	}
	if (pic != NULL) {
		IOFreeData(pic, picsz);
	}
	if (why == NULL) {
		if (dead) {
			why = "session error (the EVENT line says which)";
		} else if (out < frames) {
			(void)snprintf(whytext, sizeof(whytext), "%u of %u frames came out", out, frames);
			why = whytext;
		} else if (x.failed != 0 || x.dropped != 0) {
			(void)snprintf(whytext, sizeof(whytext), "%u frames with an error, %u dropped", x.failed, x.dropped);
			why = whytext;
		} else if (x.broken != 0) {
			(void)snprintf(whytext, sizeof(whytext), "%u frame buffers do not begin with a start code or hold no slice",
			    x.broken);
			why = whytext;
		} else if ((x.ps & 7) != 7) {
			(void)snprintf(whytext, sizeof(whytext), "parameter sets missing (VPS/SPS/PPS mask %#x):"
			    " try lv_venc_hdr=%u", x.ps, s_ve_hdr != 0 ? 0 : 1);
			why = whytext;
		} else if (intra && x.idr != frames) {
			(void)snprintf(whytext, sizeof(whytext), "%u of %u frames are IDR (%u I, %u P)", x.idr, frames, x.intra,
			    x.pfr);
			why = whytext;
		} else if (!intra && (x.pfr == 0 || x.idr == 0)) {
			(void)snprintf(whytext, sizeof(whytext), "%u IDR and %u P frames: both expected", x.idr, x.pfr);
			why = whytext;
		}
	}
	if (why != NULL) {
		LOG("t=%u TEST ENCODE FAILED: %s", ms(), why);
		return;
	}
	LOG("t=%u TEST ENCODE PASSED: %u frames (%u IDR, %u I, %u P), %u bytes, parameter sets %s, %u rejected settings,"
	    " %u us in all", ms(), out, x.idr, x.intra, x.pfr, x.bytes, where, rejects, us_since(tstart));
}

/* the pump runs (d5_start): the encoder may be used */
static void
ve_start(void)
{
	uint32_t test = 0;
	PE_parse_boot_argn("lv_venc_qp", &s_ve_qp, sizeof(s_ve_qp));
	PE_parse_boot_argn("lv_venc_hdr", &s_ve_hdr, sizeof(s_ve_hdr));
	PE_parse_boot_argn("lv_venc_out", &s_ve_out, sizeof(s_ve_out));
	PE_parse_boot_argn("lv_venc_propms", &s_ve_propms, sizeof(s_ve_propms));
	PE_parse_boot_argn("lv_venc_log", &s_ve_log, sizeof(s_ve_log));
	s_ve_qp = MIN(s_ve_qp, 51u);
	s_ve_ready = true;
	PE_parse_boot_argn("lv_venc_test", &test, sizeof(test));
	if (test != 0) {
		ve_test(test);
	}
}

'''

sub('''/* level 7: the pump and the service */
static void
d5_start(void)''', ENC + '''/* level 7: the pump and the service */
static void
d5_start(void)''')

open(path, 'w', newline='\n').write(s)
print('mk_venusenc: ok')
