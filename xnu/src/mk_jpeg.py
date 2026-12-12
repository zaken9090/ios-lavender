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
  sel 5  decode: +0x00 the JPEG's surface, +0x04 its size, +0x08 the picture's surface (its pixel format: 420f/v,
         422f/v, 444f/v, BGRA, RGBA), +0x4c / +0x50 the output size (1, 1/2, 1/4, 1/8), +0x5c = 1: crop +0x60..+0x6c.
         Baseline JPEGs (SOF0/1, Huffman, one interleaved scan, restart markers); others -> unsupported (the
         Live Photo movie decodes the intermediate JPEGs back through it).
  sel 1, 3 (the old asynchronous decode / encode): not made, written down.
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
	uint64_t acc;           /* the bit writer: the low bits pending, oldest highest */
	uint32_t bits;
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

/* whole bytes out of the accumulator (0xff stuffed with a 0) until fewer than 8 bits are left */
static inline void
lvj_drain(struct lvj_out *o)
{
	while (o->bits >= 8) {
		uint8_t b = (uint8_t)(o->acc >> (o->bits - 8));
		lvj_byte(o, b);
		if (b == 0xff) {
			lvj_byte(o, 0);         /* byte stuffing */
		}
		o->bits -= 8;
	}
	o->acc &= (1ull << o->bits) - 1;
}

/* up to 32 bits: written out four bytes at a time (one check for room and for 0xff) */
static inline void
lvj_put(struct lvj_out *o, uint32_t code, uint32_t size)
{
	o->acc = (o->acc << size) | (code & (uint32_t)((1ull << size) - 1));
	o->bits += size;
	if (o->bits < 32) {
		return;
	}
	uint32_t w = (uint32_t)(o->acc >> (o->bits - 32));
	/* a byte 0xff in w = a zero byte in ~w */
	uint32_t nw = ~w;
	bool ff = ((nw - 0x01010101u) & ~nw & 0x80808080u) != 0;
	if (!ff && o->n + 4 <= o->cap) {
		o->p[o->n] = (uint8_t)(w >> 24);
		o->p[o->n + 1] = (uint8_t)(w >> 16);
		o->p[o->n + 2] = (uint8_t)(w >> 8);
		o->p[o->n + 3] = (uint8_t)w;
		o->n += 4;
		o->bits -= 32;
		o->acc &= (1ull << o->bits) - 1;
		return;
	}
	lvj_drain(o);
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

/*
 * one 8x8 block of samples (0..255) -> quantised coefficients in natural order: the Loeffler-Ligtenberg-Moschytz
 * 8-point factorisation (12 products a row, 13-bit constants, 2 extra bits between the passes), output 8x the
 * DCT; then rounded division by 8q as a product with the reciprocal (2^24 / 8q, 24-bit shift).
 */
struct lvj_qr {
	uint32_t r[64];         /* round(2^24 / (8 q)) */
};

static void
lvj_qr_make(struct lvj_qr *qr, const uint8_t *q)
{
	for (int i = 0; i < 64; i++) {
		uint32_t d = 8u * (q[i] ? q[i] : 1);
		qr->r[i] = ((1u << 24) + d / 2) / d;
	}
}

#define LVJ_CB  13
#define LVJ_P1  2
#define LVJ_DS(x, n)    (((x) + (1 << ((n) - 1))) >> (n))

static inline void
lvj_llm(int32_t *d, int st, int sh_even, int sh_odd, int pre)
{
	int32_t t0 = d[0] + d[7 * st], t7 = d[0] - d[7 * st];
	int32_t t1 = d[st] + d[6 * st], t6 = d[st] - d[6 * st];
	int32_t t2 = d[2 * st] + d[5 * st], t5 = d[2 * st] - d[5 * st];
	int32_t t3 = d[3 * st] + d[4 * st], t4 = d[3 * st] - d[4 * st];
	int32_t t10 = t0 + t3, t13 = t0 - t3, t11 = t1 + t2, t12 = t1 - t2;
	if (pre > 0) {
		d[0] = (t10 + t11) << pre;
		d[4 * st] = (t10 - t11) << pre;
	} else {
		d[0] = LVJ_DS(t10 + t11, -pre);
		d[4 * st] = LVJ_DS(t10 - t11, -pre);
	}
	int32_t z1 = (t12 + t13) * 4433;
	d[2 * st] = LVJ_DS(z1 + t13 * 6270, sh_even);
	d[6 * st] = LVJ_DS(z1 - t12 * 15137, sh_even);
	z1 = t4 + t7;
	int32_t z2 = t5 + t6, z3 = t4 + t6, z4 = t5 + t7, z5 = (z3 + z4) * 9633;
	t4 *= 2446;
	t5 *= 16819;
	t6 *= 25172;
	t7 *= 12299;
	z1 *= -7373;
	z2 *= -20995;
	z3 = z3 * -16069 + z5;
	z4 = z4 * -3196 + z5;
	d[7 * st] = LVJ_DS(t4 + z1 + z3, sh_odd);
	d[5 * st] = LVJ_DS(t5 + z2 + z4, sh_odd);
	d[3 * st] = LVJ_DS(t6 + z2 + z3, sh_odd);
	d[st] = LVJ_DS(t7 + z1 + z4, sh_odd);
}

static void
lvj_fdct(const uint8_t *s, const struct lvj_qr *qr, int16_t *out)
{
	int32_t d[64];
	for (int i = 0; i < 64; i++) {
		d[i] = (int32_t)s[i] - 128;
	}
	for (int y = 0; y < 8; y++) {
		lvj_llm(d + y * 8, 1, LVJ_CB - LVJ_P1, LVJ_CB - LVJ_P1, LVJ_P1);
	}
	for (int x = 0; x < 8; x++) {
		lvj_llm(d + x, 8, LVJ_CB + LVJ_P1, LVJ_CB + LVJ_P1, -LVJ_P1);
	}
	for (int i = 0; i < 64; i++) {
		int32_t a = d[i];
		uint32_t m = (uint32_t)(a < 0 ? -a : a);
		int32_t r = (int32_t)(((uint64_t)m * qr->r[i] + (1u << 23)) >> 24);
		out[i] = (int16_t)(a < 0 ? -r : r);
	}
}

static inline uint32_t
lvj_cat(int32_t v)
{
	uint32_t a = (uint32_t)(v < 0 ? -v : v);
	return a == 0 ? 0 : 32 - (uint32_t)__builtin_clz(a);
}

static void
lvj_block(struct lvj_out *o, const int16_t *c, int32_t *pred, int chroma)
{
	const uint16_t *dco = chroma ? lvj_dcc_code : lvj_dcl_code, *aco = chroma ? lvj_acc_code : lvj_acl_code;
	const uint8_t *dsi = chroma ? lvj_dcc_size : lvj_dcl_size, *asi = chroma ? lvj_acc_size : lvj_acl_size;
	int32_t diff = c[0] - *pred;
	*pred = c[0];
	uint32_t n = lvj_cat(diff);
	lvj_put(o, ((uint32_t)dco[n] << n) | ((uint32_t)(diff < 0 ? diff - 1 : diff) & ((1u << n) - 1)), dsi[n] + n);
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
		lvj_put(o, ((uint32_t)aco[sym] << n) | ((uint32_t)(v < 0 ? v - 1 : v) & ((1u << n) - 1)), asi[sym] + n);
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
	struct lvj_qr qrl, qrc;
	lvj_qr_make(&qrl, ql);
	lvj_qr_make(&qrc, qc);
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
	uint32_t xs = s->csx == 2 ? 1 : 0, ys = s->csy == 2 ? 1 : 0;   /* chroma subsampling as shifts (1 or 2) */
	for (uint32_t my = 0; my < h; my += mh) {
		for (uint32_t mx = 0; mx < w; mx += mw) {
			/* an MCU wholly inside the part and the source, full range: rows copied, no clamps */
			bool inner = !s->video && mx + mw <= w && my + mh <= h && cx + mx + mw <= s->w && cy + my + mh <= s->h;
			for (uint32_t by = 0; by < vs; by++) {          /* luma blocks */
				for (uint32_t bx = 0; bx < hs; bx++) {
					if (inner) {
						const uint8_t *src = s->y + (uint64_t)(cy + my + by * 8) * s->ybpr + cx + mx + bx * 8;
						for (uint32_t j = 0; j < 8; j++) {
							memcpy(blk + j * 8, src + (uint64_t)j * s->ybpr, 8);
						}
						lvj_fdct(blk, &qrl, coef);
						lvj_block(o, coef, &pred[0], 0);
						continue;
					}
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
					lvj_fdct(blk, &qrl, coef);
					lvj_block(o, coef, &pred[0], 0);
				}
			}
			for (uint32_t ch = 0; ch + 1 < nc; ch++) {      /* Cb, Cr: one block, the MCU's middle samples */
				for (uint32_t j = 0; j < 8; j++) {
					uint32_t y = my + j * vs;
					y = cy + (y < h ? y : h - 1);
					y = y < s->h ? y : s->h - 1;
					const uint8_t *row = s->c + (uint64_t)(y >> ys) * s->cbpr;
					for (uint32_t i = 0; i < 8; i++) {
						uint32_t x = mx + i * hs;
						x = cx + (x < w ? x : w - 1);
						x = x < s->w ? x : s->w - 1;
						blk[j * 8 + i] = lvj_wide(row[(x >> xs) * 2 + ch], s->video, 1);
					}
				}
				lvj_fdct(blk, &qrc, coef);
				lvj_block(o, coef, &pred[1 + ch], 1);
			}
		}
	}
	lvj_drain(o);
	if (o->bits != 0) {
		lvj_put(o, 0x7f, 8 - o->bits);                          /* pad with ones */
		lvj_drain(o);
	}
	lvj_marker(o, 0xd9, 0);                                         /* EOI */
	return o->n;
}
/* ---- end of the encoder ---- */
/* ---- the decoder (mk_jpeg.py): baseline (SOF0/SOF1, 8-bit, Huffman), one interleaved scan, restarts ---- */
struct lvj_huff {
	uint8_t vals[256];
	int32_t maxcode[18], valptr[17];
	uint16_t mincode[17];
	uint8_t fast_n[256], fast_s[256];       /* 8-bit look-ahead: code length (0: longer) and symbol */
	int ok;
};

struct lvj_comp {
	uint8_t id, hs, vs, tq, td, ta;
	int32_t pred;
};

struct lvj_dec {
	const uint8_t *p;
	uint32_t n, pos;
	uint32_t acc;
	int bits, marker;
	uint16_t q[4][64];
	struct lvj_huff dc[4], ac[4];
	uint32_t w, h, nc, hmax, vmax, restart;
	struct lvj_comp c[3];
	uint8_t mcu[3][4][64];
};

/* where the picture goes: two planes (4:2:0 csy 2 / 4:2:2 csy 1 / 4:4:4 csx 1) or 32-bit BGRA / RGBA */
struct lvj_dst {
	uint8_t *y, *c;
	uint32_t ybpr, cbpr, csx, csy;
	int rgb;                /* 0 two planes, 1 BGRA, 2 RGBA */
	int video;              /* two planes in video range */
	uint32_t ow, oh;        /* the output size */
	uint32_t cx, cy, cw, ch;        /* the part of the picture shown */
	uint32_t k;             /* set by lvj_decode: cw = ow << k and ch = oh << k, else 0xff */
};

static void
lvj_build(struct lvj_huff *t, const uint8_t *bits, const uint8_t *vals, uint32_t nv)
{
	memset(t, 0, sizeof(*t));
	memcpy(t->vals, vals, nv > 256 ? 256 : nv);
	int32_t code = 0, k = 0;
	for (int l = 1; l <= 16; l++) {
		t->valptr[l] = k;
		t->mincode[l] = (uint16_t)code;
		code += bits[l - 1];
		k += bits[l - 1];
		t->maxcode[l] = bits[l - 1] ? code - 1 : -1;
		code <<= 1;
	}
	t->maxcode[17] = 0x7fffffff;
	/* the fast table */
	code = 0;
	k = 0;
	for (int l = 1; l <= 8; l++) {
		for (int i = 0; i < bits[l - 1]; i++, k++, code++) {
			int span = 1 << (8 - l);
			for (int j = 0; j < span; j++) {
				t->fast_n[(code << (8 - l)) | j] = (uint8_t)l;
				t->fast_s[(code << (8 - l)) | j] = vals[k];
			}
		}
		code <<= 1;
	}
	t->ok = 1;
}

static inline void
lvj_fill(struct lvj_dec *d)
{
	while (d->bits <= 24) {
		uint32_t b = 0;
		if (!d->marker && d->pos < d->n) {
			b = d->p[d->pos];
			if (b == 0xff) {
				uint32_t nx = d->pos + 1 < d->n ? d->p[d->pos + 1] : 0xd9;
				if (nx == 0) {
					d->pos += 2;
				} else {
					d->marker = 1;          /* a marker: zeros from here */
					b = 0;
				}
			} else {
				d->pos++;
			}
		}
		d->acc |= b << (24 - d->bits);
		d->bits += 8;
	}
}

static inline uint32_t
lvj_get(struct lvj_dec *d, int n)
{
	if (n == 0) {
		return 0;
	}
	lvj_fill(d);
	uint32_t v = d->acc >> (32 - n);
	d->acc <<= n;
	d->bits -= n;
	return v;
}

static inline int
lvj_sym(struct lvj_dec *d, const struct lvj_huff *t)
{
	lvj_fill(d);
	uint32_t look = d->acc >> 24;
	int l = t->fast_n[look];
	if (l != 0) {
		d->acc <<= l;
		d->bits -= l;
		return t->fast_s[look];
	}
	int32_t code = (int32_t)lvj_get(d, 8);
	for (l = 9; l <= 16; l++) {
		code = (code << 1) | (int32_t)lvj_get(d, 1);
		if (code <= t->maxcode[l]) {
			return t->vals[(t->valptr[l] + code - t->mincode[l]) & 0xff];
		}
	}
	return -1;
}

static inline int32_t
lvj_extend(uint32_t v, int n)
{
	return n == 0 ? 0 : (v < (1u << (n - 1)) ? (int32_t)v - (1 << n) + 1 : (int32_t)v);
}

/* the inverse of lvj_llm: one column (st 8) or row (st 1) in place, results >> sh */
static inline void
lvj_illm(int32_t *d, int st, int sh)
{
	int32_t z2 = d[2 * st], z3 = d[6 * st];
	int32_t z1 = (z2 + z3) * 4433;
	int32_t t2 = z1 - z3 * 15137, t3 = z1 + z2 * 6270;
	z2 = d[0];
	z3 = d[4 * st];
	int32_t t0 = (z2 + z3) * (1 << LVJ_CB), t1 = (z2 - z3) * (1 << LVJ_CB);
	int32_t t10 = t0 + t3, t13 = t0 - t3, t11 = t1 + t2, t12 = t1 - t2;
	t0 = d[7 * st];
	t1 = d[5 * st];
	t2 = d[3 * st];
	t3 = d[st];
	z1 = t0 + t3;
	z2 = t1 + t2;
	z3 = t0 + t2;
	int32_t z4 = t1 + t3, z5 = (z3 + z4) * 9633;
	t0 *= 2446;
	t1 *= 16819;
	t2 *= 25172;
	t3 *= 12299;
	z1 *= -7373;
	z2 *= -20995;
	z3 = z3 * -16069 + z5;
	z4 = z4 * -3196 + z5;
	t0 += z1 + z3;
	t1 += z2 + z4;
	t2 += z2 + z3;
	t3 += z1 + z4;
	d[0] = LVJ_DS(t10 + t3, sh);
	d[7 * st] = LVJ_DS(t10 - t3, sh);
	d[st] = LVJ_DS(t11 + t2, sh);
	d[6 * st] = LVJ_DS(t11 - t2, sh);
	d[2 * st] = LVJ_DS(t12 + t1, sh);
	d[5 * st] = LVJ_DS(t12 - t1, sh);
	d[3 * st] = LVJ_DS(t13 + t0, sh);
	d[4 * st] = LVJ_DS(t13 - t0, sh);
}

/* one block: Huffman, dequantise, inverse DCT into 64 samples */
static int
lvj_dblock(struct lvj_dec *d, struct lvj_comp *c, uint8_t *out)
{
	int32_t F[64];
	memset(F, 0, sizeof(F));
	const struct lvj_huff *dc = &d->dc[c->td & 3], *ac = &d->ac[c->ta & 3];
	if (!dc->ok || !ac->ok) {
		return -1;
	}
	int s = lvj_sym(d, dc);
	if (s < 0 || s > 11) {
		return -1;
	}
	c->pred += lvj_extend(lvj_get(d, s), s);
	const uint16_t *q = d->q[c->tq & 3];
	F[0] = c->pred * q[0];
	for (int k = 1; k < 64;) {
		int rs = lvj_sym(d, ac);
		if (rs < 0) {
			return -1;
		}
		int r = rs >> 4, n = rs & 15;
		if (n == 0) {
			if (r != 15) {
				break;                  /* EOB */
			}
			k += 16;
			continue;
		}
		k += r;
		if (k > 63) {
			return -1;
		}
		int nat = lvj_zigzag[k];
		F[nat] = lvj_extend(lvj_get(d, n), n) * q[nat];
		k++;
	}
	for (int i = 0; i < 64; i++) {
		F[i] = F[i] > 2047 ? 2047 : F[i] < -2048 ? -2048 : F[i];
	}
	for (int x = 0; x < 8; x++) {           /* columns, 2 extra bits kept */
		lvj_illm(F + x, 8, LVJ_CB - LVJ_P1);
	}
	for (int y = 0; y < 8; y++) {           /* rows: 8x the samples less the 2 bits, +128 */
		int32_t *r = F + y * 8;
		lvj_illm(r, 1, LVJ_CB + LVJ_P1 + 3);
		for (int x = 0; x < 8; x++) {
			int32_t a = r[x] + 128;
			out[y * 8 + x] = (uint8_t)(a < 0 ? 0 : a > 255 ? 255 : a);
		}
	}
	return 0;
}

static inline uint8_t
lvj_narrow(int v, int chroma)
{
	return (uint8_t)(chroma ? 128 + (((v - 128) * 224) >> 8) : 16 + ((v * 219) >> 8));
}

/* one output pixel from the MCU's local point (lx, ly) */
static inline void
lvj_put_px(const struct lvj_dec *d, const struct lvj_dst *o, uint32_t ox, uint32_t oy, uint32_t lx, uint32_t ly)
{
	int v[3] = { 0, 128, 128 };
	for (uint32_t ci = 0; ci < d->nc; ci++) {
		const struct lvj_comp *c = &d->c[ci];
		uint32_t cx = c->hs == d->hmax ? lx : lx >> 1, cyy = c->vs == d->vmax ? ly : ly >> 1;
		v[ci] = d->mcu[ci][(cyy >> 3) * c->hs + (cx >> 3)][(cyy & 7) * 8 + (cx & 7)];
	}
	if (o->rgb) {
		int cu = v[1] - 128, cv = v[2] - 128, Y = v[0];
		int R = Y + ((359 * cv) >> 8), G = Y - ((88 * cu + 183 * cv) >> 8), B = Y + ((454 * cu) >> 8);
		uint8_t *px = o->y + (uint64_t)oy * o->ybpr + ox * 4;
		px[o->rgb == 1 ? 2 : 0] = (uint8_t)(R < 0 ? 0 : R > 255 ? 255 : R);
		px[1] = (uint8_t)(G < 0 ? 0 : G > 255 ? 255 : G);
		px[o->rgb == 1 ? 0 : 2] = (uint8_t)(B < 0 ? 0 : B > 255 ? 255 : B);
		px[3] = 0xff;
		return;
	}
	o->y[(uint64_t)oy * o->ybpr + ox] = o->video ? lvj_narrow(v[0], 0) : (uint8_t)v[0];
	if (o->c != NULL && (ox & (o->csx - 1)) == 0 && (oy & (o->csy - 1)) == 0) {
		uint8_t *cp = o->c + (uint64_t)(oy / o->csy) * o->cbpr + (ox / o->csx) * 2;
		cp[0] = o->video ? lvj_narrow(v[1], 1) : (uint8_t)v[1];
		cp[1] = o->video ? lvj_narrow(v[2], 1) : (uint8_t)v[2];
	}
}

/* the decoded MCU at (mx, my) into the output pixels whose picture point falls inside it */
static void
lvj_put_mcu(struct lvj_dec *d, const struct lvj_dst *o, uint32_t mx, uint32_t my)
{
	uint32_t mw = 8 * d->hmax, mh = 8 * d->vmax;
	if (my + mh <= o->cy || mx + mw <= o->cx || my >= o->cy + o->ch || mx >= o->cx + o->cw) {
		return;
	}
	if (o->k == 0 && !o->rgb && !o->video && d->c[0].hs == d->hmax && d->c[0].vs == d->vmax &&
	    (d->nc == 1 || o->c == NULL || (o->csx == 2 && o->csy == 2))) {
		/* full size into full-range two planes (4:2:0 or luma only): rows of luma copied, chroma per 2x2 */
		uint32_t lx0 = mx < o->cx ? o->cx - mx : 0, ly0 = my < o->cy ? o->cy - my : 0;
		uint32_t ex = (o->cx + o->cw < d->w ? o->cx + o->cw : d->w) - mx, ey = (o->cy + o->ch < d->h ? o->cy + o->ch : d->h) - my;
		uint32_t lx1 = mw < ex ? mw : ex, ly1 = mh < ey ? mh : ey;
		uint32_t hs0 = d->c[0].hs;
		for (uint32_t ly = ly0; ly < ly1; ly++) {
			uint8_t *yr = o->y + (uint64_t)(my + ly - o->cy) * o->ybpr + (mx - o->cx);
			const uint8_t *b0 = d->mcu[0][(ly >> 3) * hs0];
			for (uint32_t lx = lx0; lx < lx1; lx++) {
				yr[lx] = b0[(lx >> 3) * 64 + (ly & 7) * 8 + (lx & 7)];
			}
			uint32_t oy = my + ly - o->cy;
			if (o->c == NULL || (oy & 1) != 0) {
				continue;
			}
			uint8_t *cr = o->c + (uint64_t)(oy >> 1) * o->cbpr;
			for (uint32_t lx = lx0; lx < lx1; lx++) {
				uint32_t ox = mx + lx - o->cx;
				if (ox & 1) {
					continue;
				}
				uint8_t cbv = 128, crv = 128;
				if (d->nc == 3) {
					const struct lvj_comp *c1 = &d->c[1];
					uint32_t cxx = c1->hs == d->hmax ? lx : lx >> 1, cyy = c1->vs == d->vmax ? ly : ly >> 1;
					uint32_t at = (cyy & 7) * 8 + (cxx & 7), bl = (cyy >> 3) * c1->hs + (cxx >> 3);
					cbv = d->mcu[1][bl][at];
					crv = d->mcu[2][bl][at];
				}
				cr[ox] = cbv;
				cr[ox + 1] = crv;
			}
		}
		return;
	}
	if (o->k != 0xff) {
		/* power-of-two scale k: picture point = crop origin + (output << k), no divisions */
		uint32_t k = o->k, st = 1u << k;
		uint32_t oy0 = my > o->cy ? (my - o->cy + st - 1) >> k : 0, ox0 = mx > o->cx ? (mx - o->cx + st - 1) >> k : 0;
		for (uint32_t oy = oy0; oy < o->oh; oy++) {
			uint32_t sy = o->cy + (oy << k);
			if (sy >= my + mh || sy >= d->h) {
				break;
			}
			for (uint32_t ox = ox0; ox < o->ow; ox++) {
				uint32_t sx = o->cx + (ox << k);
				if (sx >= mx + mw || sx >= d->w) {
					break;
				}
				lvj_put_px(d, o, ox, oy, sx - mx, sy - my);
			}
		}
		return;
	}
	/* first output row / column whose picture point is >= the MCU's start */
	uint32_t oy0 = my > o->cy ? (uint32_t)(((uint64_t)(my - o->cy) * o->oh + o->ch - 1) / o->ch) : 0;
	uint32_t ox0 = mx > o->cx ? (uint32_t)(((uint64_t)(mx - o->cx) * o->ow + o->cw - 1) / o->cw) : 0;
	for (uint32_t oy = oy0; oy < o->oh; oy++) {
		uint32_t sy = o->cy + (uint32_t)((uint64_t)oy * o->ch / o->oh);
		if (sy >= my + mh || sy >= d->h) {
			break;
		}
		uint32_t ly = sy - my;
		for (uint32_t ox = ox0; ox < o->ow; ox++) {
			uint32_t sx = o->cx + (uint32_t)((uint64_t)ox * o->cw / o->ow);
			if (sx >= mx + mw || sx >= d->w) {
				break;
			}
			lvj_put_px(d, o, ox, oy, sx - mx, ly);
		}
	}
}

static inline uint32_t
lvj_be16(const uint8_t *p)
{
	return (uint32_t)p[0] << 8 | p[1];
}

/* the header only: size and components (returns 0 when a supported baseline picture) */
static int
lvj_decode(struct lvj_dec *d, const uint8_t *p, uint32_t n, const struct lvj_dst *o, int header_only)
{
	memset(d, 0, sizeof(*d));
	d->p = p;
	d->n = n;
	uint32_t i = 0;
	while (i + 1 < n && !(p[i] == 0xff && p[i + 1] == 0xd8)) {
		i++;
	}
	if (i + 1 >= n) {
		return -1;
	}
	i += 2;
	for (;;) {
		while (i < n && p[i] != 0xff) {
			i++;
		}
		while (i < n && p[i] == 0xff) {
			i++;
		}
		if (i + 2 >= n) {
			return -1;
		}
		uint8_t m = p[i++];
		if (m == 0xd8 || (m >= 0xd0 && m <= 0xd7) || m == 0x01) {
			continue;
		}
		if (m == 0xd9) {
			return -1;                      /* EOI before a scan */
		}
		uint32_t len = lvj_be16(p + i);
		if (len < 2 || i + len > n) {
			return -1;
		}
		const uint8_t *s = p + i + 2;
		uint32_t sl = len - 2;
		if (m == 0xdb) {                        /* DQT */
			for (uint32_t k = 0; k < sl;) {
				uint32_t pq = s[k] >> 4, tq = s[k] & 3;
				k++;
				for (int z = 0; z < 64 && k < sl; z++) {
					d->q[tq][lvj_zigzag[z]] = pq ? (uint16_t)lvj_be16(s + k) : s[k];
					k += pq ? 2 : 1;
				}
			}
		} else if (m == 0xc4) {                 /* DHT */
			for (uint32_t k = 0; k + 17 <= sl;) {
				uint32_t tc = s[k] >> 4, th = s[k] & 3, nv = 0;
				for (uint32_t b = 0; b < 16; b++) {
					nv += s[k + 1 + b];
				}
				if (nv > 256 || k + 17 + nv > sl) {
					return -1;
				}
				lvj_build(tc ? &d->ac[th] : &d->dc[th], s + k + 1, s + k + 17, nv);
				k += 17 + nv;
			}
		} else if (m == 0xc0 || m == 0xc1) {    /* SOF0 / SOF1 */
			if (sl < 6 || s[0] != 8) {
				return -1;
			}
			d->h = lvj_be16(s + 1);
			d->w = lvj_be16(s + 3);
			d->nc = s[5];
			if ((d->nc != 1 && d->nc != 3) || sl < 6 + 3 * d->nc || d->w == 0 || d->h == 0) {
				return -1;
			}
			d->hmax = d->vmax = 1;
			for (uint32_t c = 0; c < d->nc; c++) {
				d->c[c].id = s[6 + 3 * c];
				d->c[c].hs = s[7 + 3 * c] >> 4;
				d->c[c].vs = s[7 + 3 * c] & 15;
				d->c[c].tq = s[8 + 3 * c] & 3;
				if (d->c[c].hs < 1 || d->c[c].hs > 2 || d->c[c].vs < 1 || d->c[c].vs > 2) {
					return -1;
				}
				d->hmax = d->c[c].hs > d->hmax ? d->c[c].hs : d->hmax;
				d->vmax = d->c[c].vs > d->vmax ? d->c[c].vs : d->vmax;
			}
			if (d->nc == 1) {
				d->c[0].hs = d->c[0].vs = 1;
				d->hmax = d->vmax = 1;
			}
			if (header_only) {
				return 0;
			}
		} else if ((m >= 0xc2 && m <= 0xcf) && m != 0xc4 && m != 0xc8 && m != 0xcc) {
			return -2;                      /* progressive, lossless, arithmetic: not here */
		} else if (m == 0xdd) {                 /* DRI */
			d->restart = lvj_be16(s);
		} else if (m == 0xda) {                 /* SOS */
			if (d->w == 0 || sl < 1 || s[0] != d->nc || sl < 1 + 2 * d->nc) {
				return -2;              /* (one interleaved scan with every component only) */
			}
			for (uint32_t c = 0; c < d->nc; c++) {
				uint8_t id = s[1 + 2 * c];
				for (uint32_t k = 0; k < d->nc; k++) {
					if (d->c[k].id == id) {
						d->c[k].td = s[2 + 2 * c] >> 4;
						d->c[k].ta = s[2 + 2 * c] & 15;
					}
				}
			}
			d->pos = i + len;
			break;
		}
		i += len;
	}
	struct lvj_dst od = *o;
	od.k = 0xff;
	for (uint32_t k = 0; k <= 3; k++) {
		if (od.ow << k == od.cw && od.oh << k == od.ch) {
			od.k = k;
		}
	}
	o = &od;
	uint32_t mw = 8 * d->hmax, mh = 8 * d->vmax, nx = (d->w + mw - 1) / mw, ny = (d->h + mh - 1) / mh, left = d->restart;
	for (uint32_t my = 0; my < ny; my++) {
		for (uint32_t mx = 0; mx < nx; mx++) {
			if (d->restart != 0) {
				if (left == 0) {
					/* RSTn: drop the bits, step over the marker, predictors to 0 */
					d->acc = 0;
					d->bits = 0;
					d->marker = 0;
					while (d->pos + 1 < d->n && !(d->p[d->pos] == 0xff && d->p[d->pos + 1] >= 0xd0 && d->p[d->pos + 1] <= 0xd7)) {
						d->pos++;
					}
					d->pos += 2;
					for (uint32_t c = 0; c < d->nc; c++) {
						d->c[c].pred = 0;
					}
					left = d->restart;
				}
				left--;
			}
			for (uint32_t c = 0; c < d->nc; c++) {
				struct lvj_comp *cp = &d->c[c];
				for (uint32_t b = 0; b < (uint32_t)cp->hs * cp->vs; b++) {
					if (lvj_dblock(d, cp, d->mcu[c][b]) != 0) {
						return -3;
					}
				}
			}
			lvj_put_mcu(d, o, mx * mw, my * mh);
		}
	}
	return 0;
}
/* ---- end of the decoder ---- */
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

/* sel 5: the JPEG in surface +0x00 decoded into surface +0x08 (its pixel format), size +0x4c/+0x50, crop at +0x5c */
static struct lvj_dec s_jpeg_dec;       /* (under s_jpeg_lock) */

static IOReturn
lvj_request_decode(const uint8_t *rq, const char *who, uint32_t n)
{
	uint32_t sid, ssize, did, ow, oh, crop, cr[4];
	memcpy(&sid, rq, 4);
	memcpy(&ssize, rq + 4, 4);
	memcpy(&did, rq + 8, 4);
	memcpy(&ow, rq + 0x4c, 4);
	memcpy(&oh, rq + 0x50, 4);
	memcpy(&crop, rq + 0x5c, 4);
	memcpy(cr, rq + 0x60, 16);
	SweetSurface *s = sweet_surface_copy(sid), *d = sweet_surface_copy(did);
	IOReturn r = kIOReturnSuccess;
	uint64_t t0 = mach_absolute_time();
	uint32_t f = d != NULL ? d->pixelFormat : 0, jw = 0, jh = 0;
	struct lvj_dst o;
	bzero(&o, sizeof(o));
	uint8_t *sva = s != NULL ? (uint8_t *)s->kernelAddress() : NULL, *dva = d != NULL ? (uint8_t *)d->kernelAddress() : NULL;
	if (sva == NULL || dva == NULL) {
		r = kIOReturnBadArgument;
		goto out;
	}
	switch (f) {
	case 0x34323066: case 0x34323076: o.csx = 2; o.csy = 2; break;         /* 420f 420v */
	case 0x34323266: case 0x34323276: o.csx = 2; o.csy = 1; break;         /* 422f 422v */
	case 0x34343466: case 0x34343476: o.csx = 1; o.csy = 1; break;         /* 444f 444v */
	case 0x42475241: o.rgb = 1; break;                                      /* BGRA */
	case 0x52474241: o.rgb = 2; break;                                      /* RGBA */
	default: r = kIOReturnUnsupported; goto out;
	}
	if (!o.rgb && d->planeCount < 2) {
		r = kIOReturnUnsupported;
		goto out;
	}
	{
		uint32_t len = ssize != 0 && ssize < s->allocSize ? ssize : s->allocSize;
		if (s->gpuPool && s->scanoutPhys != 0 && s->memory != NULL && s->memory->getLength() < (1ull << 31)) {
			uint8_t *c = (uint8_t *)topaz_gpu_pool_cached(s->scanoutPhys);
			if (c != NULL) {
				sva = c;
			}
		}
		sweet_dcache_flush((vm_offset_t)sva, len);
		uint32_t soff = s->planeCount ? s->planes[0].offset : s->offset;
		const uint8_t *jp = sva + soff;
		len = len > soff ? len - soff : 0;
		if (lvj_decode(&s_jpeg_dec, jp, len, &o, 1) != 0) {
			r = kIOReturnUnsupported;
			goto out;
		}
		jw = s_jpeg_dec.w;
		jh = s_jpeg_dec.h;
		o.cx = 0;
		o.cy = 0;
		o.cw = jw;
		o.ch = jh;
		if (crop == 1 && cr[2] != 0 && cr[3] != 0 && cr[0] + cr[2] <= jw && cr[1] + cr[3] <= jh) {
			o.cx = cr[0];
			o.cy = cr[1];
			o.cw = cr[2];
			o.ch = cr[3];
		}
		o.ow = ow ? ow : o.cw;
		o.oh = oh ? oh : o.ch;
		if (o.ow > d->width) {
			o.ow = d->width;
		}
		if (o.oh > d->height) {
			o.oh = d->height;
		}
		if (o.rgb) {
			const struct sweet_surface_plane *pl = &d->planes[0];
			o.y = dva + (d->planeCount ? pl->offset : d->offset);
			o.ybpr = d->planeCount ? pl->bytesPerRow : d->bytesPerRow;
		} else {
			o.y = dva + d->planes[0].offset;
			o.ybpr = d->planes[0].bytesPerRow;
			o.c = dva + d->planes[1].offset;
			o.cbpr = d->planes[1].bytesPerRow;
			o.video = (f & 0xff) == 'v';
		}
		int e = lvj_decode(&s_jpeg_dec, jp, len, &o, 0);
		if (e != 0) {
			r = e == -2 ? kIOReturnUnsupported : kIOReturnError;
		}
		sweet_dcache_flush((vm_offset_t)dva, d->allocSize);
		sweet_surface_touch(d);
	}
out:
	if (n < s_jpeg_log) {
		uint64_t ns;
		absolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
		LOG("decode %u by %s: surface %u (%u) %ux%u -> surface %u %ux%u '%c%c%c%c' crop %u (%u,%u %ux%u): %#x in %llu us",
		    n, who, sid, ssize, jw, jh, did, o.ow, o.oh, (f >> 24) & 0xff, (f >> 16) & 0xff, (f >> 8) & 0xff, f & 0xff, crop,
		    cr[0], cr[1], cr[2], cr[3], r, ns / 1000);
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
	if (selector == 5) {
		const uint8_t *rq = (const uint8_t *)args->structureInput;
		if (rq == NULL || args->structureInputSize < 0x70) {
			return kIOReturnBadArgument;
		}
		IOLockLock(s_jpeg_lock);
		IOReturn r = lvj_request_decode(rq, fWho, n);
		IOLockUnlock(s_jpeg_lock);
		if (args->structureOutput != NULL) {
			bzero(args->structureOutput, args->structureOutputSize);
		}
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
