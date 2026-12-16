"""lavender: M2S 4:2:0 scaling (zoom) without a call per pixel (patch 1472).

In the Camera's Video mode a zoom turns the preview rotation (2304x1296 '420v' window -> 1080x1920) into a scaled
one, which went through the per-pixel loop (m2s_place and m2s_fetch for every pixel, range converted twice):
~152 ms a frame, so the preview lagged and shook while zooming (run zm1216b, lv_m2s_log=5000). Now 4:2:0 to 4:2:0
with a scale and any rotation walks each destination row with a fixed source step: luma bilinear and chroma
nearest exactly as m2s_fetch (bit-exact on the host for all 8 orientations, scales up and down, sub-rectangles),
the range converted only when source and destination differ: 152 -> 67 ms a zoomed preview frame on the phone
(run zm1216c; preview correct at 1.4x). The rows are split between the calling thread and lv_m2s_sbands (default 4)
kernel threads on the Silver cores, weighted 100 : lv_m2s_swt (default 100) each: ~40 ms (runs zm1216d-g; swt 40 44 ms,
60 41, 150 42). Boot-args lv_m2s_scale=0: the per-pixel loop; lv_m2s_sbands=0: one thread.

usage: python mk_m2sscale.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


FN = r'''/* lavender (mk_m2sscale.py): 4:2:0 to 4:2:0 with a scale (zoom) and any rotation, without a call per pixel:
 * the source place moves by a fixed step along a destination row; luma bilinear, chroma nearest, as m2s_fetch */
static uint32_t s_m2s_scale = 1;        /* lv_m2s_scale=0: the per-pixel loop */

static void
m2s_scale420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t x0, uint32_t y0, uint32_t stepx,
    uint32_t stepy, uint32_t dx, uint32_t dy, uint32_t dw, uint32_t dh, bool nearest, uint32_t jlo, uint32_t jhi)
{
	const struct sweet_surface_plane *sy = &s->s->planes[0], *sc = &s->s->planes[1];
	const struct sweet_surface_plane *ty = &d->s->planes[0], *tc = &d->s->planes[1];
	const uint8_t *sY = s->va + sy->offset, *sC = s->va + sc->offset;
	const uint32_t sbpr = sy->bytesPerRow, cbpr = sc->bytesPerRow, sw = s->w, sh = s->h, sch = sc->height;
	const int conv = s->full == d->full ? 0 : (s->full ? 1 : 2);   /* 1: full to video, 2: video to full */
	for (uint32_t tj = jlo; tj < jhi; tj += 64) {
		for (uint32_t ti = 0; ti < dw; ti += 64) {
			uint32_t end = ti + 64 < dw ? ti + 64 : dw;
			for (uint32_t j = tj; j < jhi && j < tj + 64; j++) {
				uint32_t y = dy + j, cy = y / 2;
				uint8_t *yrow = d->va + ty->offset + (uint64_t)y * ty->bytesPerRow;
				uint8_t *crow = ((y & 1) == 0 && cy < tc->height) ? d->va + tc->offset + (uint64_t)cy * tc->bytesPerRow : NULL;
				uint32_t u0, v0, u1, v1;
				m2s_place(rot, tf, dw, dh, ti, j, &u0, &v0);
				m2s_place(rot, tf, dw, dh, ti + 1 < dw ? ti + 1 : ti, j, &u1, &v1);
				int64_t fx = (int64_t)x0 + (int64_t)u0 * stepx + stepx / 2 - 0x8000;
				int64_t fy = (int64_t)y0 + (int64_t)v0 * stepy + stepy / 2 - 0x8000;
				const int64_t gx = ((int64_t)u1 - (int64_t)u0) * stepx, gy = ((int64_t)v1 - (int64_t)v0) * stepy;
				for (uint32_t i = ti; i < end; i++, fx += gx, fy += gy) {
					uint32_t px = fx > 0 ? (uint32_t)fx : 0, py = fy > 0 ? (uint32_t)fy : 0;
					uint32_t x = px >> 16, yy = py >> 16;
					x = x < sw ? x : sw - 1;
					yy = yy < sh ? yy : sh - 1;
					const uint8_t *yr = sY + (uint64_t)yy * sbpr;
					int Y;
					if (nearest || x + 1 >= sw || yy + 1 >= sh) {
						Y = yr[x];
					} else {
						int ax = (int)((px >> 8) & 0xff), ay = (int)((py >> 8) & 0xff);
						const uint8_t *yr2 = yr + sbpr;
						int top = yr[x] * (256 - ax) + yr[x + 1] * ax, bot = yr2[x] * (256 - ax) + yr2[x + 1] * ax;
						Y = (top * (256 - ay) + bot * ay) >> 16;
					}
					if (conv == 2) {
						Y = clamp8(((Y - 16) * 298) >> 8);
					} else if (conv == 1) {
						Y = 16 + ((Y * 219) >> 8);
					}
					uint32_t X = dx + i;
					yrow[X] = (uint8_t)Y;
					if (crow != NULL && (X & 1) == 0) {
						uint32_t cyy = yy / 2 < sch ? yy / 2 : sch - 1;
						const uint8_t *cr = sC + (uint64_t)cyy * cbpr + (x / 2) * 2;
						int U = cr[0], V = cr[1];
						if (conv == 2) {
							U = clamp8(128 + (((U - 128) * 292) >> 8));
							V = clamp8(128 + (((V - 128) * 292) >> 8));
						} else if (conv == 1) {
							U = 128 + (((U - 128) * 224) >> 8);
							V = 128 + (((V - 128) * 224) >> 8);
						}
						crow[X] = (uint8_t)U;
						crow[X + 1] = (uint8_t)V;
					}
				}
			}
		}
	}
}

/* (mk_m2sscale.py) the scaled rows split: the calling thread and lv_m2s_sbands threads on the Silver cores */
extern "C" void thread_bind_cluster_type(thread_t, char, bool);
#define M2S_NSB 4
static uint32_t s_m2s_sbands = 4, s_m2s_swt = 100, s_m2s_sthreads;    /* default: 4 Silver bands, weight 100 */
static IOLock *s_m2s_slock;
static volatile uint32_t s_m2s_sgen, s_m2s_sdone;
static struct {
	const struct m2pic *s, *d;
	int rot;
	uint32_t tf, x0, y0, stepx, stepy, dx, dy, dw, dh, n;
	bool nearest;
	uint32_t j[M2S_NSB + 2];
} s_sj;

static void
m2s_sband_worker(void *arg, wait_result_t)
{
	const uint32_t k = (uint32_t)(uintptr_t)arg;  /* band k + 1 (band 0: the caller) */
	thread_bind_cluster_type(current_thread(), 'E', false);
	IOLockLock(s_m2s_slock);
	uint32_t seen = 0;                      /* jobs count from 1 */
	for (;;) {
		while (s_m2s_sgen == seen) {
			IOLockSleep(s_m2s_slock, (void *)&s_m2s_sgen, THREAD_UNINT);
		}
		seen = s_m2s_sgen;
		IOLockUnlock(s_m2s_slock);
		OSMemoryBarrier();
		m2s_scale420(s_sj.s, s_sj.d, s_sj.rot, s_sj.tf, s_sj.x0, s_sj.y0, s_sj.stepx, s_sj.stepy, s_sj.dx, s_sj.dy, s_sj.dw, s_sj.dh,
		    s_sj.nearest, s_sj.j[k + 1], s_sj.j[k + 2]);
		OSMemoryBarrier();
		IOLockLock(s_m2s_slock);
		if (++s_m2s_sdone == s_sj.n) {
			IOLockWakeup(s_m2s_slock, (void *)&s_m2s_sdone, false);
		}
	}
}

static void
m2s_scale420_split(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t x0, uint32_t y0, uint32_t stepx,
    uint32_t stepy, uint32_t dx, uint32_t dy, uint32_t dw, uint32_t dh, bool nearest)
{
	if (s_m2s_sbands != 0 && s_m2s_slock == NULL) {
		s_m2s_slock = IOLockAlloc();
		for (uint32_t k = 0; s_m2s_slock != NULL && k < s_m2s_sbands; k++) {
			thread_t t;
			if (kernel_thread_start((thread_continue_t)m2s_sband_worker, (void *)(uintptr_t)k, &t) != KERN_SUCCESS) {
				break;
			}
			thread_deallocate(t);
			s_m2s_sthreads++;
		}
	}
	uint32_t n = s_m2s_slock != NULL ? s_m2s_sthreads : 0;
	if (n == 0 || dh < 128) {
		m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, dh);
		return;
	}
	/* rows by weight: the caller (Gold) 100, a Silver band s_m2s_swt; bands of whole 64-row tiles, even */
	uint32_t tw = 100 + n * s_m2s_swt, acc = 100;
	s_sj.j[0] = 0;
	for (uint32_t k = 0; k <= n; k++) {
		s_sj.j[k + 1] = k == n ? dh : (uint32_t)((uint64_t)dh * acc / tw) & ~63u;
		acc += s_m2s_swt;
	}
	s_sj.s = s; s_sj.d = d; s_sj.rot = rot; s_sj.tf = tf; s_sj.x0 = x0; s_sj.y0 = y0; s_sj.stepx = stepx; s_sj.stepy = stepy;
	s_sj.dx = dx; s_sj.dy = dy; s_sj.dw = dw; s_sj.dh = dh; s_sj.nearest = nearest; s_sj.n = n;
	OSMemoryBarrier();
	IOLockLock(s_m2s_slock);
	s_m2s_sdone = 0;
	s_m2s_sgen++;
	IOLockWakeup(s_m2s_slock, (void *)&s_m2s_sgen, false);
	IOLockUnlock(s_m2s_slock);
	m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, s_sj.j[1]);
	IOLockLock(s_m2s_slock);
	uint64_t dl;
	clock_interval_to_deadline(200, kMillisecondScale, &dl);
	while (s_m2s_sdone < n) {
		if (IOLockSleepDeadline(s_m2s_slock, (void *)&s_m2s_sdone, *(AbsoluteTime *)&dl, THREAD_UNINT) == THREAD_TIMED_OUT) {
			break;
		}
	}
	bool ok = s_m2s_sdone >= n;
	IOLockUnlock(s_m2s_slock);
	OSMemoryBarrier();
	if (!ok) {              /* stuck bands: the whole picture here, the bands off from now on */
		LOG("scaled rows: the Silver bands did not finish in 200 ms; off from now on");
		s_m2s_sthreads = 0;
		m2s_scale420(s, d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest, 0, dh);
	}
}
'''

sub('''/* 4:2:0 to 4:2:0 of the same size and range: luma bytes and chroma pairs moved, in 32x32 tiles */''',
    FN + '''
/* 4:2:0 to 4:2:0 of the same size and range: luma bytes and chroma pairs moved, in 32x32 tiles */''')
sub('''		/* 64x64 tiles: a rotation walks the source down a column */''',
    '''		if (!plain && s_m2s_scale && s.kind == M2_YUV420 && d.kind == M2_YUV420) {    /* (mk_m2sscale.py) */
			m2s_scale420_split(&s, &d, rot, tf, x0, y0, stepx, stepy, dx, dy, dw, dh, nearest);
			dh = 0;
		}
		/* 64x64 tiles: a rotation walks the source down a column */''')
sub('''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));''',
    '''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));
	PE_parse_boot_argn("lv_m2s_scale", &s_m2s_scale, sizeof(s_m2s_scale));     /* (mk_m2sscale.py) */
	PE_parse_boot_argn("lv_m2s_sbands", &s_m2s_sbands, sizeof(s_m2s_sbands));
	PE_parse_boot_argn("lv_m2s_swt", &s_m2s_swt, sizeof(s_m2s_swt));
	s_m2s_sbands = s_m2s_sbands > M2S_NSB ? M2S_NSB : s_m2s_sbands;
	s_m2s_swt = s_m2s_swt < 5 ? 5 : s_m2s_swt > 200 ? 200 : s_m2s_swt;''')
open(path, 'w', newline='\n').write(s)
print('mk_m2sscale: ok')
