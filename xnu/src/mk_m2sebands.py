"""lavender: M2S 4:2:0 rotations in bands on the Silver cores (patch 1471).

Recorded video ran at ~22 frames a second while the ISP delivered 30: mediaserverd's preview rotation (the
2304x1296 '420v' window into a 1080x1920 surface) took 32-40 ms of wall time a frame but only ~17 ms of CPU; the
four Gold cores were ~90 % busy and the thread waited for one (runs mr1216a/b, pf1216a). A faster loop did not
help. Now with lv_m2s_ebands=N (1..4) the destination rows of both planes are split into N bands done by kernel
threads bound to the E (Silver) cluster, and the calling thread sleeps until they are done, so the Gold core is
free meanwhile. 0: as before. If the bands do not finish in 200 ms the caller does the whole picture itself and
the bands stay off.

usage: python mk_m2sebands.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''/* 4:2:0 to 4:2:0 of the same size and range: luma bytes and chroma pairs moved, in 32x32 tiles */
static void
m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox = 0, uint32_t oy = 0)
{
''', '''/* lavender (mk_m2sebands.py): destination rows j0..j1 of one plane (es 1: bytes, 2: pairs) */
static void
m2s_move_rows(const uint8_t *src, uint32_t sbpr, uint8_t *dst, uint32_t dbpr, uint32_t w, uint32_t h, uint32_t es,
    int rot, uint32_t tf, uint32_t j0, uint32_t j1)
{
	for (uint32_t j = j0; j < j1; j++) {
		uint8_t *row = dst + (uint64_t)j * dbpr;
		uint32_t u, v, u1, v1;
		m2s_place(rot, tf, w, h, 0, j, &u, &v);
		m2s_place(rot, tf, w, h, w > 1 ? 1 : 0, j, &u1, &v1);
		int64_t off = (int64_t)v * sbpr + es * u;
		int64_t step = ((int64_t)v1 * sbpr + es * u1) - off;
		if (es == 1) {
			for (uint32_t i = 0; i < w; i++, off += step) {
				row[i] = src[off];
			}
		} else {
			uint16_t *crow = (uint16_t *)(void *)row;
			for (uint32_t i = 0; i < w; i++, off += step) {
				uint16_t pair;
				memcpy(&pair, src + off, 2);
				crow[i] = pair;
			}
		}
	}
}

extern "C" void thread_bind_cluster_type(thread_t, char, bool);
#define M2S_NEBAND 4
static uint32_t s_m2s_ebands;           /* lv_m2s_ebands: Silver band threads (0 = off) */
static uint32_t s_m2s_bthreads;
static uint32_t s_m2s_skip;             /* DIAG lv_m2s_skip */
static IOLock *s_m2s_block;
static volatile uint32_t s_m2s_gen;
static volatile uint32_t s_m2s_bdone;
static struct {
	const uint8_t *src[2];
	uint8_t *dst[2];
	uint32_t sbpr[2], dbpr[2], w[2], h[2];
	int rot;
	uint32_t tf, n;
} s_m2s_job;

static void
m2s_band(uint32_t k)
{
	for (uint32_t pl = 0; pl < 2; pl++) {
		uint32_t h = s_m2s_job.h[pl], j0 = h * k / s_m2s_job.n, j1 = h * (k + 1) / s_m2s_job.n;
		m2s_move_rows(s_m2s_job.src[pl], s_m2s_job.sbpr[pl], s_m2s_job.dst[pl], s_m2s_job.dbpr[pl], s_m2s_job.w[pl], h,
		    pl + 1, s_m2s_job.rot, s_m2s_job.tf, j0, j1);
	}
}

static void
m2s_band_worker(void *arg, wait_result_t)
{
	const uint32_t k = (uint32_t)(uintptr_t)arg;
	thread_bind_cluster_type(current_thread(), 'E', false);
	IOLockLock(s_m2s_block);
	uint32_t seen = 0;                      /* jobs count from 1: a thread started late still sees the first */
	for (;;) {
		while (s_m2s_gen == seen) {
			IOLockSleep(s_m2s_block, (void *)&s_m2s_gen, THREAD_UNINT);
		}
		seen = s_m2s_gen;
		IOLockUnlock(s_m2s_block);
		OSMemoryBarrier();
		m2s_band(k);
		OSMemoryBarrier();
		IOLockLock(s_m2s_block);
		s_m2s_bdone++;
		if (s_m2s_bdone == s_m2s_job.n) {
			IOLockWakeup(s_m2s_block, (void *)&s_m2s_bdone, false);
		}
	}
}

/* true when the Silver bands did the whole picture (s_m2s_lock held: one job at a time) */
static bool
m2s_ebands_run(void)
{
	if (s_m2s_ebands == 0) {
		return false;
	}
	if (s_m2s_block == NULL) {
		s_m2s_block = IOLockAlloc();
		for (uint32_t k = 0; s_m2s_block != NULL && k < s_m2s_ebands; k++) {
			thread_t t;
			if (kernel_thread_start((thread_continue_t)m2s_band_worker, (void *)(uintptr_t)k, &t) != KERN_SUCCESS) {
				break;
			}
			thread_deallocate(t);
			s_m2s_bthreads++;
		}
		if (s_m2s_bthreads != s_m2s_ebands) {
			s_m2s_ebands = 0;               /* (a band without its thread would never finish) */
			return false;
		}
	}
	s_m2s_job.n = s_m2s_ebands;
	OSMemoryBarrier();
	IOLockLock(s_m2s_block);
	s_m2s_bdone = 0;
	s_m2s_gen++;
	IOLockWakeup(s_m2s_block, (void *)&s_m2s_gen, false);
	uint64_t dl;
	clock_interval_to_deadline(200, kMillisecondScale, &dl);
	while (s_m2s_bdone < s_m2s_job.n) {
		if (IOLockSleepDeadline(s_m2s_block, (void *)&s_m2s_bdone, *(AbsoluteTime *)&dl, THREAD_UNINT) == THREAD_TIMED_OUT &&
		    s_m2s_bdone < s_m2s_job.n) {
			break;
		}
	}
	bool ok = s_m2s_bdone >= s_m2s_job.n;
	IOLockUnlock(s_m2s_block);
	OSMemoryBarrier();
	if (!ok) {
		LOG("Silver bands did not finish in 200 ms (%u of %u): off from now on", s_m2s_bdone, s_m2s_job.n);
		s_m2s_ebands = 0;
	}
	return ok;
}

/* 4:2:0 to 4:2:0 of the same size and range: luma bytes and chroma pairs moved, in 32x32 tiles */
static void
m2s_move420(const struct m2pic *s, const struct m2pic *d, int rot, uint32_t tf, uint32_t ox = 0, uint32_t oy = 0)
{
	if (s_m2s_skip) {                       /* DIAG */
		return;
	}
	if (s_m2s_ebands != 0) {                /* (mk_m2sebands.py) */
		const struct sweet_surface_plane *ey = &s->s->planes[0], *ec = &s->s->planes[1];
		const struct sweet_surface_plane *fy = &d->s->planes[0], *fc = &d->s->planes[1];
		s_m2s_job.src[0] = s->va + ey->offset + (uint64_t)oy * ey->bytesPerRow + ox;
		s_m2s_job.src[1] = s->va + ec->offset + (uint64_t)(oy / 2) * ec->bytesPerRow + ox;
		s_m2s_job.dst[0] = d->va + fy->offset;
		s_m2s_job.dst[1] = d->va + fc->offset;
		s_m2s_job.sbpr[0] = ey->bytesPerRow;
		s_m2s_job.sbpr[1] = ec->bytesPerRow;
		s_m2s_job.dbpr[0] = fy->bytesPerRow;
		s_m2s_job.dbpr[1] = fc->bytesPerRow;
		s_m2s_job.w[0] = d->w;
		s_m2s_job.h[0] = d->h;
		s_m2s_job.w[1] = d->w / 2;
		s_m2s_job.h[1] = d->h / 2;
		s_m2s_job.rot = rot;
		s_m2s_job.tf = tf;
		if (m2s_ebands_run()) {
			return;
		}
	}
''')
sub('''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));''',
    '''	PE_parse_boot_argn("lv_m2s_log", &s_m2s_log, sizeof(s_m2s_log));
	PE_parse_boot_argn("lv_m2s_ebands", &s_m2s_ebands, sizeof(s_m2s_ebands));   /* (mk_m2sebands.py) */
	s_m2s_ebands = s_m2s_ebands > M2S_NEBAND ? M2S_NEBAND : s_m2s_ebands;
	PE_parse_boot_argn("lv_m2s_skip", &s_m2s_skip, sizeof(s_m2s_skip));''')
open(path, 'w', newline='\n').write(s)
print('mk_m2sebands: ok')
