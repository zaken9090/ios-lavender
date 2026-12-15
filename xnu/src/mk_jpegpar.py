r"""lavender: the JPEG encoder in strips on several cores, with restart markers (patch 1461).

In Photo mode (Live Photo on) BWIrisStagingNode compresses every camera frame (up to 30 a second:
AVCapturePhotoOutput's Live Photo movie frame duration is 1/30) into an intermediate JPEG through CMPhoto's
hardware path, our AppleJPEGDriver: the ring of the last ~1.5 s of frames for the Live Photo movie. An iPhone does
it on its JPEG block; here one 1504x1128 frame took 45-55 ms of one Gold core (~780 KB at CMPhoto's quality), which
held the Photo preview at ~18 frames a second and mediaserverd at 130-220 % CPU (runs gp1215e/f, jb1215b).

Now the frame is coded in strips of whole MCU rows at the same time: the caller's thread takes the first strip,
lv_jpeg_par worker threads on the Silver cores (default 4; 0 = one thread as before) the others, sized by the
cores' speed (lv_jpeg_swt: a Silver core's share against a Gold one's 100, default 40), at an ordinary
priority (lv_jpeg_pri, default 31): at the kernel's 81 they took the CPU from the preview chain (3-5 frames a
second, run jp1215a). The file has a restart
interval of one MCU row (DRI), so every row ends byte-aligned with an RST marker and its DC predictions start
again: each strip is coded alone and the strips are put one after the other. Baseline JPEG as before, same tables
and quality; restart markers are part of baseline (CMPhoto's and our decoder read them). A strip that does not fit
its buffer: the whole frame again on one thread.

usage: python mk_jpegpar.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderJpeg.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


# the encoder: a range of MCU rows, optional head / tail, optional restart interval of one MCU row
a = s.index('static uint32_t\nlvj_encode(')
b = s.index('/* ---- end of the encoder ---- */')
s = s[:a] + r'''#define LVJ_HEAD        1u      /* (mk_jpegpar.py) SOI .. SOS written */
#define LVJ_TAIL        2u      /* the last bits and EOI written */
#define LVJ_RST         4u      /* restart interval of one MCU row (DRI in the head, RSTn after each row) */

/* the MCU rows of the part (cx, cy, w, h) in this subsampling */
static uint32_t
lvj_mcu_rows(uint32_t h, uint32_t sub)
{
	uint32_t mh = sub == 0 ? 16 : 8;
	return (h + mh - 1) / mh;
}

/*
 * The file, or (mk_jpegpar.py) a part of it: MCU rows row0 .. row1 - 1; parts: LVJ_HEAD, LVJ_TAIL, LVJ_RST.
 * sub: 0 4:2:0, 1 4:2:2, 2 4:4:4, 4 grey. (cx, cy, w, h): the part of the source written.
 * Returns the length; o->over set when the destination was too small.
 */
static uint32_t
lvj_encode(struct lvj_out *o, const struct lvj_src *s, uint32_t cx, uint32_t cy, uint32_t w, uint32_t h,
    uint32_t sub, const uint8_t *ql, const uint8_t *qc, uint32_t row0 = 0, uint32_t row1 = ~0u,
    uint32_t parts = LVJ_HEAD | LVJ_TAIL)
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
	uint32_t mw = 8 * hs, mh = 8 * vs;
	if (parts & LVJ_HEAD) {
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
		if (parts & LVJ_RST) {                                          /* DRI: one MCU row */
			uint32_t ri = (w + mw - 1) / mw;
			lvj_marker(o, 0xdd, 4);
			lvj_byte(o, (uint8_t)(ri >> 8));
			lvj_byte(o, (uint8_t)ri);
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
	}

	const uint32_t rows = (h + mh - 1) / mh;
	row1 = row1 < rows ? row1 : rows;
	int32_t pred[3] = { 0, 0, 0 };
	uint8_t blk[64];
	int16_t coef[64];
	uint32_t xs = s->csx == 2 ? 1 : 0, ys = s->csy == 2 ? 1 : 0;   /* chroma subsampling as shifts (1 or 2) */
	for (uint32_t row = row0; row < row1; row++) {
		uint32_t my = row * mh;
		if (parts & LVJ_RST) {
			pred[0] = pred[1] = pred[2] = 0;                        /* each row is a restart interval */
		}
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
						const uint8_t *rowp = s->y + (uint64_t)y * s->ybpr;
						for (uint32_t i = 0; i < 8; i++) {
							uint32_t x = mx + bx * 8 + i;
							x = cx + (x < w ? x : w - 1);
							x = x < s->w ? x : s->w - 1;
							blk[j * 8 + i] = lvj_wide(rowp[x], s->video, 0);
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
					const uint8_t *rowp = s->c + (uint64_t)(y >> ys) * s->cbpr;
					for (uint32_t i = 0; i < 8; i++) {
						uint32_t x = mx + i * hs;
						x = cx + (x < w ? x : w - 1);
						x = x < s->w ? x : s->w - 1;
						blk[j * 8 + i] = lvj_wide(rowp[(x >> xs) * 2 + ch], s->video, 1);
					}
				}
				lvj_fdct(blk, &qrc, coef);
				lvj_block(o, coef, &pred[1 + ch], 1);
			}
		}
		if ((parts & LVJ_RST) && row + 1 < rows) {              /* the row's end: bits padded with ones, RSTn */
			lvj_drain(o);
			if (o->bits != 0) {
				lvj_put(o, 0x7f, 8 - o->bits);
				lvj_drain(o);
			}
			lvj_marker(o, (uint8_t)(0xd0 + (row & 7)), 0);
		}
	}
	if (parts & LVJ_TAIL) {
		lvj_drain(o);
		if (o->bits != 0) {
			lvj_put(o, 0x7f, 8 - o->bits);                          /* pad with ones */
			lvj_drain(o);
		}
		lvj_marker(o, 0xd9, 0);                                         /* EOI */
	}
	return o->n;
}
''' + s[b:]

# a forward declaration for the worker before lvj_request: put the worker right before lvj_request
sub('''static IOReturn
lvj_request(const uint8_t *rq, uint32_t *len, const char *who, uint32_t n)
{''', '''extern "C" void thread_bind_cluster_type(thread_t, char, bool);
/* lavender (mk_jpegpar.py): strips of the frame on worker threads (Silver cores) */
#define LVJ_NPAR 6
static uint32_t s_jpar = 4, s_jpar_wt = 40, s_jpar_threads, s_jpar_pri = 31;
extern "C" kern_return_t kernel_thread_start_priority(thread_continue_t, void *, integer_t, thread_t *);
static IOLock *s_jpar_lock;
static uint32_t s_jpar_gen, s_jpar_done;
static struct {
	const struct lvj_src *src;
	uint32_t cx, cy, w, h, sub;
	const uint8_t *ql, *qc;
} s_jpar_job;
static struct {
	uint8_t *buf;
	uint32_t cap, row0, row1;
	struct lvj_out o;
} s_jpar_part[LVJ_NPAR];

/* (mk_jpegpar.py) worker k: its strip of each job, on a Silver core */
static void
lvj_par_worker(void *arg, wait_result_t)
{
	const unsigned k = (unsigned)(uintptr_t)arg;
	uint32_t seen = 0;
	thread_bind_cluster_type(current_thread(), 'E', false);
	IOLockLock(s_jpar_lock);
	for (;;) {
		while (s_jpar_gen == seen) {
			IOLockSleep(s_jpar_lock, (void *)&s_jpar_gen, THREAD_UNINT);
		}
		seen = s_jpar_gen;
		IOLockUnlock(s_jpar_lock);
		struct lvj_out *o = &s_jpar_part[k].o;
		o->p = s_jpar_part[k].buf;
		o->cap = s_jpar_part[k].cap;
		if (s_jpar_part[k].row0 < s_jpar_part[k].row1 && o->p != NULL) {
			lvj_encode(o, s_jpar_job.src, s_jpar_job.cx, s_jpar_job.cy, s_jpar_job.w, s_jpar_job.h, s_jpar_job.sub,
			    s_jpar_job.ql, s_jpar_job.qc, s_jpar_part[k].row0, s_jpar_part[k].row1,
			    LVJ_RST | (s_jpar_part[k].row1 >= lvj_mcu_rows(s_jpar_job.h, s_jpar_job.sub) ? LVJ_TAIL : 0));
		} else {
			o->n = 0;
			o->over = 0;
		}
		IOLockLock(s_jpar_lock);
		s_jpar_done++;
		IOLockWakeup(s_jpar_lock, (void *)&s_jpar_done, false);
	}
}

/*
 * (mk_jpegpar.py) the whole file into o: the head and the first strip here, the other strips on the workers, put
 * after it. False when a strip did not fit its buffer (o then holds nothing usable).
 */
static bool
lvj_encode_par(struct lvj_out *o, const struct lvj_src *src, uint32_t cx, uint32_t cy, uint32_t w, uint32_t h,
    uint32_t sub, const uint8_t *ql, const uint8_t *qc)
{
	const uint32_t rows = lvj_mcu_rows(h, sub), nw = s_jpar_threads;
	const uint32_t total = 100 + nw * s_jpar_wt;
	uint32_t at = (rows * 100 + total / 2) / total;              /* the caller's (Gold) share first */
	at = at < 1 ? 1 : at > rows ? rows : at;
	s_jpar_job.src = src;
	s_jpar_job.cx = cx;
	s_jpar_job.cy = cy;
	s_jpar_job.w = w;
	s_jpar_job.h = h;
	s_jpar_job.sub = sub;
	s_jpar_job.ql = ql;
	s_jpar_job.qc = qc;
	for (uint32_t k = 0; k < nw; k++) {
		uint32_t r1 = k + 1 == nw ? rows : at + ((rows - at) * (k + 1) + nw / 2) / nw;
		s_jpar_part[k].row0 = at + ((rows - at) * k + nw / 2) / nw;
		s_jpar_part[k].row1 = r1 > rows ? rows : r1;
	}
	IOLockLock(s_jpar_lock);
	s_jpar_done = 0;
	s_jpar_gen++;
	IOLockWakeup(s_jpar_lock, (void *)&s_jpar_gen, false);
	IOLockUnlock(s_jpar_lock);
	lvj_encode(o, src, cx, cy, w, h, sub, ql, qc, 0, at, LVJ_HEAD | LVJ_RST | (at >= rows ? LVJ_TAIL : 0));
	IOLockLock(s_jpar_lock);
	while (s_jpar_done < nw) {
		IOLockSleep(s_jpar_lock, (void *)&s_jpar_done, THREAD_UNINT);
	}
	IOLockUnlock(s_jpar_lock);
	bool ok = !o->over;
	for (uint32_t k = 0; k < nw && ok; k++) {
		const struct lvj_out *p = &s_jpar_part[k].o;
		if (p->over || o->n + p->n > o->cap) {
			ok = false;
			break;
		}
		memcpy(o->p + o->n, p->p, p->n);
		o->n += p->n;
	}
	return ok;
}

static IOReturn
lvj_request(const uint8_t *rq, uint32_t *len, const char *who, uint32_t n)
{''')

sub('''			lvj_encode(&o, &src, cx, cy, w, h, sub, ql, qc);
			if (o.over) {''', '''			/* (mk_jpegpar.py) in strips on several cores when there are workers and rows enough; else on one */
			if (s_jpar_threads == 0 || lvj_mcu_rows(h, sub) < 4 * (s_jpar_threads + 1) ||
			    !lvj_encode_par(&o, &src, cx, cy, w, h, sub, ql, qc)) {
				lvj_encode(&o, &src, cx, cy, w, h, sub, ql, qc);
			}
			if (o.over) {''')

sub('''	PE_parse_boot_argn("lv_jpeg_log", &s_jpeg_log, sizeof(s_jpeg_log));
	s_jpeg_lock = IOLockAlloc();''', '''	PE_parse_boot_argn("lv_jpeg_log", &s_jpeg_log, sizeof(s_jpeg_log));
	s_jpeg_lock = IOLockAlloc();
	/* (mk_jpegpar.py) the strip workers, a buffer each */
	PE_parse_boot_argn("lv_jpeg_par", &s_jpar, sizeof(s_jpar));
	PE_parse_boot_argn("lv_jpeg_swt", &s_jpar_wt, sizeof(s_jpar_wt));
	PE_parse_boot_argn("lv_jpeg_pri", &s_jpar_pri, sizeof(s_jpar_pri));
	s_jpar_pri = s_jpar_pri < 4 ? 4 : s_jpar_pri > 95 ? 95 : s_jpar_pri;
	s_jpar = s_jpar > LVJ_NPAR ? LVJ_NPAR : s_jpar;
	s_jpar_wt = s_jpar_wt < 5 ? 5 : s_jpar_wt > 200 ? 200 : s_jpar_wt;
	s_jpar_lock = s_jpar != 0 ? IOLockAlloc() : NULL;
	for (uint32_t k = 0; s_jpar_lock != NULL && k < s_jpar; k++) {
		s_jpar_part[k].cap = 2u << 20;
		s_jpar_part[k].buf = (uint8_t *)IOMallocData(s_jpar_part[k].cap);
		thread_t t;
		if (s_jpar_part[k].buf == NULL ||
		    kernel_thread_start_priority((thread_continue_t)lvj_par_worker, (void *)(uintptr_t)k, (integer_t)s_jpar_pri, &t) != KERN_SUCCESS) {
			break;
		}
		thread_deallocate(t);
		s_jpar_threads++;
	}''')

open(path, 'w', newline='\n').write(s)
print('mk_jpegpar: ok')
