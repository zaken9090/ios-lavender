"""lavender: Portrait's per-frame steps beside each other and quicker (patch 1572).

Portrait gave 18.4 frames a second: the tick did, one after the other, the back camera's picture (13 ms), the telephoto's
(9 ms), the depth feed (19 ms) and the second camera's colour picture (11 ms) and its fit.
- The second camera's colour picture is made on its own thread while the tick makes the back camera's (lv_duo_par=0: in line,
  as before); the tick waits for it before the depth feed, which reads it.
- The depth feed's shrink read the picture a byte at a time from a surface that is not cached, with a division per pixel; it
  now copies a line at a time into a cached line and adds columns from a table.

usage: python mk_duopar.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/LavenderIsp.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80])
    s = s.replace(a, b)


sub('''isp_duo_fill(SweetSurface *d)
{
	uint64_t pa = 0;
	const uint8_t *raw = NULL;
	uint32_t rw = 0, rh = 0, rs = 0;
	uint8_t *dv = (uint8_t *)d->kernelAddress();
	if (dv == NULL || d->planeCount < 2 || lv_cam2_frame(&pa, &raw, &rw, &rh, &rs) == 0 || rw < 2 * DUO_W || rh < 2 * DUO_H) {
		return false;
	}
''', '''isp_duo_colour(void)                    /* lavender (mk_duopar.py) the second camera's colour picture into s_duo_pic */
{
	uint64_t pa = 0;
	const uint8_t *raw = NULL;
	uint32_t rw = 0, rh = 0, rs = 0;
	if (lv_cam2_frame(&pa, &raw, &rw, &rh, &rs) == 0 || rw < 2 * DUO_W || rh < 2 * DUO_H) {
		return false;
	}
''')
sub('''	s_tk2[3] += mach_absolute_time() - q0;          /* (mk_isptick2.py) */
	/* the main camera sees 0.5413 of its 2000x1500 pixels in the second's 1296x972: 1082x812 */
''', '''	s_tk2[3] += mach_absolute_time() - q0;          /* (mk_isptick2.py) */
	return true;
}

/* lavender (mk_duopar.py): the colour picture on its own thread while the tick makes the back camera's */
static thread_call_t s_duo_tc;
static IOLock *s_duo_lock;
static volatile uint32_t s_duo_state;   /* 0 idle, 1 working, 2 done, 3 failed */
static uint32_t s_duo_par = 1;

static void
isp_duo_work(thread_call_param_t, thread_call_param_t)
{
	const bool ok = isp_duo_colour();
	IOLockLock(s_duo_lock);
	s_duo_state = ok ? 2 : 3;
	IOLockWakeup(s_duo_lock, (event_t)&s_duo_state, false);
	IOLockUnlock(s_duo_lock);
}

static void
isp_duo_kick(void)
{
	if (s_duo_lock == NULL) {
		(void)PE_parse_boot_argn("lv_duo_par", &s_duo_par, sizeof(s_duo_par));
		s_duo_lock = IOLockAlloc();
		s_duo_tc = thread_call_allocate_with_options(isp_duo_work, NULL, THREAD_CALL_PRIORITY_HIGH, THREAD_CALL_OPTIONS_ONCE);
	}
	if (s_duo_par == 0 || s_duo_lock == NULL || s_duo_tc == NULL || s_duo_state != 0) {
		return;
	}
	s_duo_state = 1;
	thread_call_enter(s_duo_tc);
}

/* until the thread is done (its picture is read from here on) */
static void
isp_duo_wait(void)
{
	if (s_duo_lock == NULL) {
		return;
	}
	IOLockLock(s_duo_lock);
	while (s_duo_state == 1) {
		IOLockSleep(s_duo_lock, (event_t)&s_duo_state, THREAD_UNINT);
	}
	IOLockUnlock(s_duo_lock);
}

static bool
isp_duo_fill(SweetSurface *d)
{
	isp_duo_wait();
	bool ok;
	if (s_duo_lock != NULL && s_duo_state >= 2) {
		ok = s_duo_state == 2;
		s_duo_state = 0;
	} else {
		ok = isp_duo_colour();
	}
	uint8_t *dv = (uint8_t *)d->kernelAddress();
	if (!ok || dv == NULL || d->planeCount < 2 || s_duo_pic == NULL) {
		return false;
	}
	/* the main camera sees 0.5413 of its 2000x1500 pixels in the second's 1296x972: 1082x812 */
''')
sub('''static bool isp_duo_fill(SweetSurface *d);
''', '''static bool isp_duo_fill(SweetSurface *d);
static void isp_duo_kick(void);         /* lavender (mk_duopar.py) */
static void isp_duo_wait(void);
''')
sub('''		static uint64_t tk_sum[3], tk_t0;       /* lavender (mk_isptick.py) */
		static uint32_t tk_n;
''', '''		static uint64_t tk_sum[3], tk_t0;       /* lavender (mk_isptick.py) */
		static uint32_t tk_n;
		if (s_isp_run == 3 && s_duo && s_dep_asked) {
			isp_duo_kick();                 /* lavender (mk_duopar.py) */
		}
''')
sub('''		if (s_isp_run == 3) {
			isp_second(fno, now, bi.sid);   /* lavender (mk_isptele.py) */
''', '''		if (s_isp_run == 3) {
			isp_duo_wait();                 /* lavender (mk_duopar.py) the depth feed reads its picture */
			isp_second(fno, now, bi.sid);   /* lavender (mk_isptele.py) */
''')
# the shrink
sub('''isp_dep_shrink(uint8_t *o, const uint8_t *p, uint32_t bpr, uint32_t w, uint32_t h)
{
	for (uint32_t y = 0; y < DEP_H; y++) {
		const uint32_t y0 = y * h / DEP_H, y1 = MAX((y + 1) * h / DEP_H, y0 + 1);
		for (uint32_t x = 0; x < DEP_W; x++) {
			const uint32_t x0 = x * w / DEP_W, x1 = MAX((x + 1) * w / DEP_W, x0 + 1);
			uint32_t v = 0;
			for (uint32_t j = y0; j < y1; j++) {
				for (uint32_t i = x0; i < x1; i++) {
					v += p[j * bpr + i];
				}
			}
			*o++ = (uint8_t)(v / ((y1 - y0) * (x1 - x0)));
		}
	}
}''', '''isp_dep_shrink(uint8_t *o, const uint8_t *p, uint32_t bpr, uint32_t w, uint32_t h)
{
	/* lavender (mk_duopar.py): a line at a time into a cached line, the columns from a table */
	static uint8_t ln[2048] __attribute__((aligned(64)));
	static uint16_t xa[DEP_W], xb[DEP_W];
	static uint32_t acc[DEP_W];
	if (w > sizeof(ln)) {
		return;
	}
	for (uint32_t x = 0; x < DEP_W; x++) {
		xa[x] = (uint16_t)(x * w / DEP_W);
		xb[x] = (uint16_t)MAX((x + 1) * w / DEP_W, (uint32_t)xa[x] + 1);
	}
	for (uint32_t y = 0; y < DEP_H; y++) {
		const uint32_t y0 = y * h / DEP_H, y1 = MAX((y + 1) * h / DEP_H, y0 + 1);
		bzero(acc, sizeof(acc));
		for (uint32_t j = y0; j < y1; j++) {
			memcpy(ln, p + (uint64_t)j * bpr, w);
			for (uint32_t x = 0; x < DEP_W; x++) {
				uint32_t v = 0;
				for (uint32_t i = xa[x]; i < xb[x]; i++) {
					v += ln[i];
				}
				acc[x] += v;
			}
		}
		for (uint32_t x = 0; x < DEP_W; x++) {
			*o++ = (uint8_t)(acc[x] / ((y1 - y0) * (uint32_t)(xb[x] - xa[x])));
		}
	}
}''')
open(p, 'w', newline='\n').write(s)
print('mk_duopar: ok')
