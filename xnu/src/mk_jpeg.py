r"""lavender: AppleJPEGDriver - a baseline JPEG encoder on the CPU for CMPhoto's "hardware" JPEG path (patch 1404).

The camera's Live Photo node (BWIrisStagingNode) makes an intermediate JPEG of a frame about three times a
second through CMPhoto with "require the hardware codec": CMPhoto then encodes only through an IOService of
class AppleJPEGDriver (user client type 0) and has no software fall-back in that mode. Without the service
every try failed ("Could not create intermediate JPEG for primary frame", error -1) and held the preview back.

What CMPhoto asks (IOConnectCallStructMethod, 0x1000 bytes in, 0x1000 out):
  sel 4  encode: +0x00 source surface ID, +0x04 its size, +0x08 destination surface ID (one plane, memory),
         +0x0c its size, +0x14 width, +0x18 height (the picture written), +0x20 flags (bit 3: quantisation
         tables given), +0x24 / +0x28 the crop origin in the source, +0x2c subsampling (0 4:2:0, 1 4:2:2,
         2 4:4:4, 4 grey), +0x58 restart markers asked, +0x5c luma and +0x9c chroma quantisation tables
         (64 bytes each, row order). Answer: a whole JFIF file (SOI .. EOI) from the destination's start and
         its length at output +0x10; kIOReturnOverrun when the destination is too small (CMPhoto grows it).
  sel 1, 3, 5 (decode, the old encode): not made, written down.
Properties: AppleJPEGNumCores 1; AppleJPEGSupportsRSTLogging / AppleInterchangeFormats / MissingEOI 0.

The encoder: the source surface's planes (4:2:0 / 4:2:2 two-plane 8-bit, video range widened to full),
an 8x8 integer DCT (a 13-bit cosine matrix), the given tables, the standard Huffman tables of ITU T.81
annex K. A GPU-pool source (the camera's frames) is read through the pool's cacheable view.

Boot-args: lv_jpeg=0 no service; lv_jpeg_log=N first N requests logged (default 20).
Lines: "LV JPEG: encode N by PROC: surface A WxH 'fmt' crop (x,y) WxH sub S -> surface B (size): N bytes in N us".

usage: python mk_jpeg.py XNU_TREE        (python mk_jpeg.py --core FILE: the encoder alone, for a host test)
"""
import math
import sys

# ---------------------------------------------------------------- tables (generated, ITU T.81 annex K)
ZIGZAG = [0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14,
          21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60,
          61, 54, 47, 55, 62, 63]
# the classic order, checked
assert ZIGZAG[:10] == [0, 1, 8, 16, 9, 2, 3, 10, 17, 24], ZIGZAG[:10]
assert sorted(ZIGZAG) == list(range(64)) and ZIGZAG[-3:] == [55, 62, 63]

DC_L_BITS = [0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0]
DC_C_BITS = [0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0]
DC_VALS = list(range(12))
AC_L_BITS = [0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7d]
AC_L_VALS = bytes.fromhex(
    '01020300041105122131410613516107227114328191a1082342b1c11552d1f0'
    '2433627282090a161718191a25262728292a3435363738393a43444546474849'
    '4a535455565758595a636465666768696a737475767778797a838485868788'
    '898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5'
    'c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8'
    'f9fa')
AC_C_BITS = [0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77]
AC_C_VALS = bytes.fromhex(
    '000102031104052131061241510761711322328108144291a1b1c109233352f0'
    '156272d10a162434e125f11718191a262728292a35363738393a434445464748'
    '494a535455565758595a636465666768696a737475767778797a82838485868788'
    '898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5'
    'c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9eaf2f3f4f5f6f7f8f9fa')
for bits, vals in ((AC_L_BITS, AC_L_VALS), (AC_C_BITS, AC_C_VALS)):
    assert sum(bits) == len(vals) == 162 and len(set(vals)) == 162, (sum(bits), len(vals))


def codes(bits, vals):
    """annex C: code and size per symbol"""
    co, si = [0] * 256, [0] * 256
    code, k = 0, 0
    for ln in range(1, 17):
        for _ in range(bits[ln - 1]):
            co[vals[k]], si[vals[k]] = code, ln
            code += 1
            k += 1
        code <<= 1
    return co, si


def carr(name, typ, xs, per=16):
    rows = [', '.join(str(x) for x in xs[i:i + per]) for i in range(0, len(xs), per)]
    return f'static const {typ} {name}[{len(xs)}] = {{\n\t' + ',\n\t'.join(rows) + '\n};\n'


# DCT matrix: T[u][x] = 1/2 C(u) cos((2x+1) u pi / 16), 13 bits
T = []
for u in range(8):
    cu = math.sqrt(0.5) if u == 0 else 1.0
    for x in range(8):
        T.append(int(round(0.5 * cu * math.cos((2 * x + 1) * u * math.pi / 16) * 8192)))

tabs = carr('lvj_zigzag', 'uint8_t', ZIGZAG) + carr('lvj_dct', 'int16_t', T, 8)
for nm, bits, vals in (('dcl', DC_L_BITS, DC_VALS), ('dcc', DC_C_BITS, DC_VALS),
                       ('acl', AC_L_BITS, AC_L_VALS), ('acc', AC_C_BITS, AC_C_VALS)):
    co, si = codes(bits, list(vals))
    tabs += carr(f'lvj_{nm}_bits', 'uint8_t', bits) + carr(f'lvj_{nm}_vals', 'uint8_t', list(vals))
    tabs += carr(f'lvj_{nm}_code', 'uint16_t', co) + carr(f'lvj_{nm}_size', 'uint8_t', si)

CORE = r'''/* ---- the encoder (mk_jpeg.py): no kernel calls, also built on the host for a test ---- */
''' + tabs + r'''
struct lvj_src {                /* the source picture: two planes, 8-bit */
	const uint8_t *y, *c;   /* luma; interleaved Cb Cr */
	uint32_t ybpr, cbpr;
	uint32_t w, h;          /* the source size */
	uint32_t csx, csy;      /* its chroma subsampling: 2 2 (4:2:0), 2 1 (4:2:2), 1 1 */
	int video;              /* video range: widened */
};

struct lvj_out {
	uint8_t *p;
	uint32_t n, cap;
	uint32_t acc, bits;     /* the bit writer */
	int over;
};

static inline void
lvj_byte(struct lvj_out *o, uint8_t b)
{
	if (o->n < o->cap) {
		o->p[o->n] = b;
	} else {
		o->over = 1;
	}
	o->n++;
}

static void
lvj_put(struct lvj_out *o, uint32_t code, uint32_t size)
{
	o->acc = (o->acc << size) | (code & ((1u << size) - 1));
	o->bits += size;
	while (o->bits >= 8) {
		uint8_t b = (uint8_t)(o->acc >> (o->bits - 8));
		lvj_byte(o, b);
		if (b == 0xff) {
			lvj_byte(o, 0);         /* byte stuffing */
		}
		o->bits -= 8;
	}
	o->acc &= (1u << o->bits) - 1;
}

static void
lvj_marker(struct lvj_out *o, uint8_t m, uint32_t len)
{
	lvj_byte(o, 0xff);
	lvj_byte(o, m);
	if (len != 0) {
		lvj_byte(o, (uint8_t)(len >> 8));
		lvj_byte(o, (uint8_t)len);
	}
}

static void
lvj_dht(struct lvj_out *o, uint8_t id, const uint8_t *bits, const uint8_t *vals, uint32_t nv)
{
	lvj_marker(o, 0xc4, 2 + 1 + 16 + nv);
	lvj_byte(o, id);
	for (int i = 0; i < 16; i++) {
		lvj_byte(o, bits[i]);
	}
	for (uint32_t i = 0; i < nv; i++) {
		lvj_byte(o, vals[i]);
	}
}

/* one 8x8 block of samples (0..255) -> quantised coefficients in natural order */
static void
lvj_fdct(const uint8_t *s, const uint8_t *q, int16_t *out)
{
	int32_t t[64];
	for (int y = 0; y < 8; y++) {
		for (int u = 0; u < 8; u++) {
			int32_t a = 0;
			for (int x = 0; x < 8; x++) {
				a += ((int32_t)s[y * 8 + x] - 128) * lvj_dct[u * 8 + x];
			}
			t[y * 8 + u] = (a + (1 << 9)) >> 10;            /* 3 bits kept */
		}
	}
	for (int u = 0; u < 8; u++) {
		for (int v = 0; v < 8; v++) {
			int32_t a = 0;
			for (int y = 0; y < 8; y++) {
				a += t[y * 8 + u] * lvj_dct[v * 8 + y];
			}
			/* a = F * 2^16; quantised with rounding to nearest */
			int32_t d = (int32_t)(q[v * 8 + u] ? q[v * 8 + u] : 1) << 16;
			int32_t r = a >= 0 ? (a + d / 2) / d : -((-a + d / 2) / d);
			out[v * 8 + u] = (int16_t)r;
		}
	}
}

static inline uint32_t
lvj_cat(int32_t v)
{
	uint32_t a = (uint32_t)(v < 0 ? -v : v), n = 0;
	while (a != 0) {
		n++;
		a >>= 1;
	}
	return n;
}

static void
lvj_block(struct lvj_out *o, const int16_t *c, int32_t *pred, int chroma)
{
	const uint16_t *dco = chroma ? lvj_dcc_code : lvj_dcl_code, *aco = chroma ? lvj_acc_code : lvj_acl_code;
	const uint8_t *dsi = chroma ? lvj_dcc_size : lvj_dcl_size, *asi = chroma ? lvj_acc_size : lvj_acl_size;
	int32_t diff = c[0] - *pred;
	*pred = c[0];
	uint32_t n = lvj_cat(diff);
	lvj_put(o, dco[n], dsi[n]);
	if (n != 0) {
		lvj_put(o, (uint32_t)(diff < 0 ? diff - 1 : diff), n);
	}
	uint32_t run = 0;
	for (int k = 1; k < 64; k++) {
		int32_t v = c[lvj_zigzag[k]];
		if (v == 0) {
			run++;
			continue;
		}
		while (run > 15) {
			lvj_put(o, aco[0xf0], asi[0xf0]);
			run -= 16;
		}
		n = lvj_cat(v);
		uint32_t sym = (run << 4) | n;
		lvj_put(o, aco[sym], asi[sym]);
		lvj_put(o, (uint32_t)(v < 0 ? v - 1 : v), n);
		run = 0;
	}
	if (run != 0) {
		lvj_put(o, aco[0], asi[0]);
	}
}

static inline uint8_t
lvj_wide(int v, int video, int chroma)
{
	if (video) {
		v = chroma ? 128 + (((v - 128) * 292) >> 8) : ((v - 16) * 298) >> 8;
	}
	return (uint8_t)(v < 0 ? 0 : v > 255 ? 255 : v);
}

/*
 * The whole file. sub: 0 4:2:0, 1 4:2:2, 2 4:4:4, 4 grey. (cx, cy, w, h): the part of the source written.
 * Returns the length; o->over set when the destination was too small.
 */
static uint32_t
lvj_encode(struct lvj_out *o, const struct lvj_src *s, uint32_t cx, uint32_t cy, uint32_t w, uint32_t h,
    uint32_t sub, const uint8_t *ql, const uint8_t *qc)
{
	uint32_t hs = sub == 0 || sub == 1 ? 2 : 1, vs = sub == 0 ? 2 : 1, nc = sub == 4 ? 1 : 3;
	if (sub == 4) {
		hs = vs = 1;
	}
	o->n = 0;
	o->acc = o->bits = 0;
	o->over = 0;
	lvj_marker(o, 0xd8, 0);                                         /* SOI */
	lvj_marker(o, 0xe0, 16);                                        /* APP0 JFIF 1.1 */
	static const uint8_t jfif[14] = { 'J', 'F', 'I', 'F', 0, 1, 1, 0, 0, 1, 0, 1, 0, 0 };
	for (int i = 0; i < 14; i++) {
		lvj_byte(o, jfif[i]);
	}
	for (uint32_t t = 0; t < (nc == 3 ? 2u : 1u); t++) {           /* DQT, zigzag order */
		const uint8_t *q = t ? qc : ql;
		lvj_marker(o, 0xdb, 67);
		lvj_byte(o, (uint8_t)t);
		for (int k = 0; k < 64; k++) {
			lvj_byte(o, q[lvj_zigzag[k]] ? q[lvj_zigzag[k]] : 1);
		}
	}
	lvj_marker(o, 0xc0, 8 + 3 * nc);                                /* SOF0 */
	lvj_byte(o, 8);
	lvj_byte(o, (uint8_t)(h >> 8));
	lvj_byte(o, (uint8_t)h);
	lvj_byte(o, (uint8_t)(w >> 8));
	lvj_byte(o, (uint8_t)w);
	lvj_byte(o, (uint8_t)nc);
	for (uint32_t i = 0; i < nc; i++) {
		lvj_byte(o, (uint8_t)(i + 1));
		lvj_byte(o, i == 0 ? (uint8_t)((hs << 4) | vs) : 0x11);
		lvj_byte(o, i == 0 ? 0 : 1);
	}
	lvj_dht(o, 0x00, lvj_dcl_bits, lvj_dcl_vals, 12);
	lvj_dht(o, 0x10, lvj_acl_bits, lvj_acl_vals, 162);
	if (nc == 3) {
		lvj_dht(o, 0x01, lvj_dcc_bits, lvj_dcc_vals, 12);
		lvj_dht(o, 0x11, lvj_acc_bits, lvj_acc_vals, 162);
	}
	lvj_marker(o, 0xda, 6 + 2 * nc);                                /* SOS */
	lvj_byte(o, (uint8_t)nc);
	for (uint32_t i = 0; i < nc; i++) {
		lvj_byte(o, (uint8_t)(i + 1));
		lvj_byte(o, i == 0 ? 0x00 : 0x11);
	}
	lvj_byte(o, 0);
	lvj_byte(o, 63);
	lvj_byte(o, 0);

	uint32_t mw = 8 * hs, mh = 8 * vs;
	int32_t pred[3] = { 0, 0, 0 };
	uint8_t blk[64];
	int16_t coef[64];
	for (uint32_t my = 0; my < h; my += mh) {
		for (uint32_t mx = 0; mx < w; mx += mw) {
			for (uint32_t by = 0; by < vs; by++) {          /* luma blocks */
				for (uint32_t bx = 0; bx < hs; bx++) {
					for (uint32_t j = 0; j < 8; j++) {
						uint32_t y = my + by * 8 + j;
						y = cy + (y < h ? y : h - 1);
						y = y < s->h ? y : s->h - 1;
						const uint8_t *row = s->y + (uint64_t)y * s->ybpr;
						for (uint32_t i = 0; i < 8; i++) {
							uint32_t x = mx + bx * 8 + i;
							x = cx + (x < w ? x : w - 1);
							x = x < s->w ? x : s->w - 1;
							blk[j * 8 + i] = lvj_wide(row[x], s->video, 0);
						}
					}
					lvj_fdct(blk, ql, coef);
					lvj_block(o, coef, &pred[0], 0);
				}
			}
			for (uint32_t ch = 0; ch + 1 < nc; ch++) {      /* Cb, Cr: one block, the MCU's middle samples */
				for (uint32_t j = 0; j < 8; j++) {
					uint32_t y = my + j * vs;
					y = cy + (y < h ? y : h - 1);
					y = y < s->h ? y : s->h - 1;
					const uint8_t *row = s->c + (uint64_t)(y / s->csy) * s->cbpr;
					for (uint32_t i = 0; i < 8; i++) {
						uint32_t x = mx + i * hs;
						x = cx + (x < w ? x : w - 1);
						x = x < s->w ? x : s->w - 1;
						blk[j * 8 + i] = lvj_wide(row[(x / s->csx) * 2 + ch], s->video, 1);
					}
				}
				lvj_fdct(blk, qc, coef);
				lvj_block(o, coef, &pred[1 + ch], 1);
			}
		}
	}
	if (o->bits != 0) {
		lvj_put(o, 0x7f, 8 - o->bits);                          /* pad with ones */
	}
	lvj_marker(o, 0xd9, 0);                                         /* EOI */
	return o->n;
}
/* ---- end of the encoder ---- */
'''

if len(sys.argv) == 3 and sys.argv[1] == '--core':
    open(sys.argv[2], 'w', newline='\n').write('#include <stdint.h>\n' + CORE)
    print('mk_jpeg: core written')
    sys.exit(0)

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


open(f'{tree}/iokit/Kernel/arm/LavenderJpeg.cpp', 'w', newline='\n').write(r'''/*
 * lavender (xnu/src/mk_jpeg.py): AppleJPEGDriver - baseline JPEG encoding on the CPU for CMPhoto (lv_jpeg, default 1).
 */
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOPlatformExpert.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <libkern/OSAtomic.h>
#include <libkern/c++/OSNumber.h>
#include "SweetSurface.h"

extern "C" int proc_selfname(char *buf, int size);
extern "C" void lv_jpeg_start(void);
extern "C" void sweet_dcache_flush(vm_offset_t addr, unsigned length);
extern "C" void *topaz_gpu_pool_cached(uint64_t pa);      /* TopazAdreno.cpp (mk_fbyuv.py) */

#define LOG(fmt, ...)       IOLog("LV JPEG: " fmt "\n", ##__VA_ARGS__)

static uint32_t s_jpeg_log = 20;
static volatile SInt32 s_jpeg_n;
static IOLock *s_jpeg_lock;             /* one encode at a time */

''' + CORE + r'''
class AppleJPEGDriver : public IOService {
	OSDeclareDefaultStructors(AppleJPEGDriver);
public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(AppleJPEGDriver, IOService);

static void
lvj_num(IOService *s, const char *key, uint32_t v)
{
	OSNumber *n = OSNumber::withNumber(v, 32);
	if (n != NULL) {
		s->setProperty(key, n);
		n->release();
	}
}

bool
AppleJPEGDriver::start(IOService *provider)
{
	if (!IOService::start(provider)) {
		return false;
	}
	setProperty(kIOUserClientClassKey, "AppleJPEGDriverUserClient");
	lvj_num(this, "AppleJPEGNumCores", 1);
	lvj_num(this, "AppleJPEGSupportsRSTLogging", 0);
	lvj_num(this, "AppleJPEGSupportsAppleInterchangeFormats", 0);
	lvj_num(this, "AppleJPEGSupportsMissingEOI", 0);
	registerService();
	return true;
}

class AppleJPEGDriverUserClient : public IOUserClient {
	OSDeclareDefaultStructors(AppleJPEGDriverUserClient);
	char fWho[24];
public:
	bool initWithTask(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties) APPLE_KEXT_OVERRIDE;
	IOReturn clientClose(void) APPLE_KEXT_OVERRIDE;
	IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
	    IOExternalMethodDispatch *dispatch, OSObject *target, void *reference) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(AppleJPEGDriverUserClient, IOUserClient);

bool
AppleJPEGDriverUserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties)
{
	if (!IOUserClient::initWithTask(owningTask, securityID, type, properties)) {
		return false;
	}
	proc_selfname(fWho, sizeof(fWho));
	if ((uint32_t)s_jpeg_n < s_jpeg_log) {
		LOG("open type %u by %s", (unsigned)type, fWho);
	}
	return true;
}

IOReturn
AppleJPEGDriverUserClient::clientClose(void)
{
	terminate();
	return kIOReturnSuccess;
}

static IOReturn
lvj_request(const uint8_t *rq, uint32_t *len, const char *who, uint32_t n)
{
	uint32_t sid, did, dsize, w, h, flags, cx, cy, sub;
	memcpy(&sid, rq, 4);
	memcpy(&did, rq + 8, 4);
	memcpy(&dsize, rq + 0x0c, 4);
	memcpy(&w, rq + 0x14, 4);
	memcpy(&h, rq + 0x18, 4);
	memcpy(&flags, rq + 0x20, 4);
	memcpy(&cx, rq + 0x24, 4);
	memcpy(&cy, rq + 0x28, 4);
	memcpy(&sub, rq + 0x2c, 4);
	static const uint8_t flat[64] = { 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16,
		16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16,
		16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16 };
	const uint8_t *ql = (flags & 8) ? rq + 0x5c : flat, *qc = (flags & 8) ? rq + 0x9c : flat;
	SweetSurface *s = sweet_surface_copy(sid), *d = sweet_surface_copy(did);
	IOReturn r = kIOReturnSuccess;
	uint64_t t0 = mach_absolute_time();
	uint32_t f = s != NULL ? s->pixelFormat : 0;
	*len = 0;
	if (sub != 0 && sub != 1 && sub != 2 && sub != 4) {
		sub = 2;
	}
	if (s == NULL || d == NULL || w == 0 || h == 0) {
		r = kIOReturnBadArgument;
	} else if (s->planeCount < 2 || (f != 0x34323066 && f != 0x34323076 && f != 0x34323266 && f != 0x34323276)) {
		r = kIOReturnUnsupported;               /* 420f 420v 422f 422v only */
	} else {
		uint8_t *sva = (uint8_t *)s->kernelAddress(), *dva = (uint8_t *)d->kernelAddress();
		if (s->gpuPool && s->scanoutPhys != 0 && s->memory != NULL && s->memory->getLength() < (1ull << 31)) {
			uint8_t *c = (uint8_t *)topaz_gpu_pool_cached(s->scanoutPhys);
			if (c != NULL) {
				sva = c;                        /* the pool's cacheable view, invalidated below */
			}
		}
		if (sva == NULL || dva == NULL) {
			r = kIOReturnNoMemory;
		} else {
			sweet_dcache_flush((vm_offset_t)sva, s->allocSize);
			struct lvj_src src;
			src.y = sva + s->planes[0].offset;
			src.c = sva + s->planes[1].offset;
			src.ybpr = s->planes[0].bytesPerRow;
			src.cbpr = s->planes[1].bytesPerRow;
			src.w = s->width;
			src.h = s->height;
			src.csx = 2;
			src.csy = (f == 0x34323066 || f == 0x34323076) ? 2 : 1;
			src.video = (f == 0x34323076 || f == 0x34323276);
			uint32_t cap = d->allocSize;
			if (dsize != 0 && dsize < cap) {
				cap = dsize;
			}
			uint32_t off = d->planeCount ? d->planes[0].offset : d->offset;
			struct lvj_out o = { dva + off, 0, cap > off ? cap - off : 0, 0, 0, 0 };
			if (cx >= src.w || cy >= src.h) {
				cx = cy = 0;
			}
			lvj_encode(&o, &src, cx, cy, w, h, sub, ql, qc);
			if (o.over) {
				r = kIOReturnOverrun;           /* CMPhoto grows the destination and asks again */
			} else {
				*len = o.n;
				sweet_dcache_flush((vm_offset_t)dva, d->allocSize);
				sweet_surface_touch(d);
			}
		}
	}
	if (n < s_jpeg_log) {
		uint64_t ns;
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		LOG("encode %u by %s: surface %u %ux%u '%c%c%c%c' crop (%u,%u) %ux%u sub %u flags %#x -> surface %u (%u): "
		    "%#x, %u bytes in %llu us", n, who, sid, s ? s->width : 0, s ? s->height : 0, (f >> 24) & 0xff,
		    (f >> 16) & 0xff, (f >> 8) & 0xff, f & 0xff, cx, cy, w, h, sub, flags, did, dsize, r, *len, ns / 1000);
	}
	OSSafeReleaseNULL(s);
	OSSafeReleaseNULL(d);
	return r;
}

IOReturn
AppleJPEGDriverUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
    __unused IOExternalMethodDispatch *dispatch, __unused OSObject *target, __unused void *reference)
{
	uint32_t n = (uint32_t)OSIncrementAtomic(&s_jpeg_n);
	if (selector == 4) {
		const uint8_t *rq = (const uint8_t *)args->structureInput;
		uint8_t *out = (uint8_t *)args->structureOutput;
		if (rq == NULL || args->structureInputSize < 0xdc || out == NULL || args->structureOutputSize < 0x14) {
			return kIOReturnBadArgument;
		}
		uint32_t len = 0;
		IOLockLock(s_jpeg_lock);
		IOReturn r = lvj_request(rq, &len, fWho, n);
		IOLockUnlock(s_jpeg_lock);
		bzero(out, args->structureOutputSize);
		memcpy(out + 0x10, &len, 4);
		return r;
	}
	if (n < s_jpeg_log) {
		LOG("sel %u by %s: in %u out %u: not made", selector, fWho, args->structureInputSize, args->structureOutputSize);
	}
	return kIOReturnUnsupported;
}

extern "C" void
lv_jpeg_start(void)
{
	uint32_t on = 1;
	PE_parse_boot_argn("lv_jpeg", &on, sizeof(on));
	if (on == 0) {
		return;
	}
	PE_parse_boot_argn("lv_jpeg_log", &s_jpeg_log, sizeof(s_jpeg_log));
	s_jpeg_lock = IOLockAlloc();
	AppleJPEGDriver *svc = OSTypeAlloc(AppleJPEGDriver);
	IOService *root = IOService::getPlatform();
	if (svc == NULL || root == NULL || !svc->init() || !svc->attach(root) || !svc->start(root)) {
		LOG("AppleJPEGDriver did not start");
		OSSafeReleaseNULL(svc);
		return;
	}
	svc->release();
	LOG("AppleJPEGDriver published (CPU baseline encoder)");
}
''')

patch(f'{tree}/iokit/conf/files.arm64', '''iokit/Kernel/arm/LavenderM2Scaler.cpp                            optional iokitcpp
''', '''iokit/Kernel/arm/LavenderM2Scaler.cpp                            optional iokitcpp
iokit/Kernel/arm/LavenderJpeg.cpp                                optional iokitcpp
''')
patch(f'{tree}/iokit/Kernel/arm/TopazModem.cpp', '''extern "C" void lv_m2s_start(void);     /* lavender (mk_m2scaler.py): LavenderM2Scaler.cpp */
''', '''extern "C" void lv_m2s_start(void);     /* lavender (mk_m2scaler.py): LavenderM2Scaler.cpp */
extern "C" void lv_jpeg_start(void);    /* lavender (mk_jpeg.py): LavenderJpeg.cpp */
''')
patch(f'{tree}/iokit/Kernel/arm/TopazModem.cpp', '''			lv_m2s_start();                         /* LavenderM2Scaler.cpp (lv_m2s=0 off, mk_m2scaler.py) */
''', '''			lv_m2s_start();                         /* LavenderM2Scaler.cpp (lv_m2s=0 off, mk_m2scaler.py) */
			lv_jpeg_start();                        /* LavenderJpeg.cpp (lv_jpeg=0 off, mk_jpeg.py) */
''')
print('mk_jpeg: ok')
