"""lavender DIAG: where a camera picture's time goes between the ISP and the panel. Test branches only.

With sweetfps=1, once a second with the SWEET CAM line:
  SWEET CAM PATH: sent [8]; written [8]; swapped [8]; written to swap MIN/AVG/MAX ms (N)
- sent: when the frame tick handed its frame to iOS, as eighths of the panel's period after the vsync tick;
- written: when the scaler finished a transfer into a surface that the panel later showed, same scale;
- swapped: when the swap that brought a new camera picture was called, same scale;
- written to swap: from the end of that transfer to that swap.

usage: python mk_campath.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(rel, subs):
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (rel, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch('iokit/Kernel/arm/SweetFramebuffer.cpp', [
    ('''static void
lv_cam_gaps(uint32_t id)
{
''', '''/* lavender DIAG (mk_campath.py) */
static uint32_t lv_cp_bins[3][8];       /* sent, written, swapped: eighths of the panel's period after the vsync tick */
static struct { uint32_t id; uint64_t at; } lv_cp_wrote[32];
static uint32_t lv_cp_next;

static unsigned
lv_cp_bin(uint64_t t)
{
	AppleCLCD *fb = sweet_cons_fb;
	const uint32_t pus = fb != NULL && fb->fPanelUS != 0 ? fb->fPanelUS : 16667;
	const uint64_t tick = sweet_fps_tick;
	uint64_t ns = 0;
	if (tick == 0) {
		return 0;
	}
	if (t < tick) {                         /* before the last tick: back from it */
		absolutetime_to_nanoseconds(tick - t, &ns);
		const uint32_t back = (uint32_t)((ns / 1000) % pus);
		return (unsigned)((pus - back) % pus * 8 / pus) & 7;
	}
	absolutetime_to_nanoseconds(t - tick, &ns);
	return (unsigned)((ns / 1000) % pus * 8 / pus) & 7;
}

extern "C" void lv_cam_path_note(uint32_t what, uint32_t id);
void
lv_cam_path_note(uint32_t what, uint32_t id)
{
	const uint64_t now = mach_absolute_time();
	if (what == 0) {
		lv_cp_bins[0][lv_cp_bin(now)]++;
	} else if (id != 0) {
		const uint32_t i = OSIncrementAtomic((volatile SInt32 *)&lv_cp_next) & 31;
		lv_cp_wrote[i].at = now;
		lv_cp_wrote[i].id = id;
	}
}

static void
lv_cam_gaps(uint32_t id)
{
	{
		static uint32_t pwas, pn;
		static uint64_t pmin, pmax, psum, pwin;
		const uint64_t t = mach_absolute_time();
		if (id != pwas && id != 0) {
			pwas = id;
			lv_cp_bins[2][lv_cp_bin(t)]++;
			uint64_t best = 0;
			for (unsigned i = 0; i < 32; i++) {
				if (lv_cp_wrote[i].id == id && lv_cp_wrote[i].at <= t && lv_cp_wrote[i].at > best) {
					best = lv_cp_wrote[i].at;
				}
			}
			if (best != 0) {
				uint64_t ns = 0;
				absolutetime_to_nanoseconds(t - best, &ns);
				if (ns < 500000000ull) {
					lv_cp_bins[1][lv_cp_bin(best)]++;
					pmin = pn == 0 || ns < pmin ? ns : pmin;
					pmax = pn == 0 || ns > pmax ? ns : pmax;
					psum += ns;
					pn++;
				}
			}
			uint64_t w = 0;
			absolutetime_to_nanoseconds(t - pwin, &w);
			if (w >= 1000000000ull) {
				uint32_t (*b)[8] = lv_cp_bins;
				IOLog("SWEET CAM PATH: sent [%u %u %u %u %u %u %u %u]; written [%u %u %u %u %u %u %u %u]; "
				    "swapped [%u %u %u %u %u %u %u %u]; written to swap %llu/%llu/%llu ms (%u)\\n",
				    b[0][0], b[0][1], b[0][2], b[0][3], b[0][4], b[0][5], b[0][6], b[0][7],
				    b[1][0], b[1][1], b[1][2], b[1][3], b[1][4], b[1][5], b[1][6], b[1][7],
				    b[2][0], b[2][1], b[2][2], b[2][3], b[2][4], b[2][5], b[2][6], b[2][7],
				    pmin / 1000000, pn ? psum / pn / 1000000 : 0, pmax / 1000000, pn);
				bzero(lv_cp_bins, sizeof(lv_cp_bins));
				pwin = t;
				pn = 0;
				psum = 0;
			}
		}
	}
'''),
])

patch('iokit/Kernel/arm/SweetFramebuffer.cpp', [
    ('''/* lavender DIAG (mk_campath.py) */
static uint32_t lv_cp_bins[3][8];''', '''/* lavender DIAG (mk_campath.py): the head of the swap record of a camera picture, twice a second */
static void
lv_cp_rechead(const void *rec)
{
	static uint32_t n;
	static uint64_t win;
	const uint64_t now = mach_absolute_time();
	uint64_t ns = 0, v[10];
	absolutetime_to_nanoseconds(now - win, &ns);
	if (ns > 1000000000ull) {
		win = now;
		n = 0;
	}
	if (n++ < 2) {
		memcpy(v, rec, sizeof(v));
		IOLog("SWEET CAM REC: now %llu tick %llu: %llx %llx %llx %llx %llx %llx %llx %llx %llx %llx\\n", now, sweet_fps_tick,
		    v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8], v[9]);
	}
}

/* lavender DIAG (mk_campath.py) */
static uint32_t lv_cp_bins[3][8];'''),
    ('''				lv_cam_gaps(get32(rec, 0x54 + 4 * layer));       /* (mk_camgaps.py) */
''', '''				lv_cp_rechead(rec);                               /* DIAG (mk_campath.py) */
				lv_cam_gaps(get32(rec, 0x54 + 4 * layer));       /* (mk_camgaps.py) */
'''),
    ('''		lv_cam_gaps(get32(rec, 0x54 + 4 * cam));        /* (mk_camgaps.py) */
''', '''		lv_cp_rechead(rec);                               /* DIAG (mk_campath.py) */
		lv_cam_gaps(get32(rec, 0x54 + 4 * cam));        /* (mk_camgaps.py) */
'''),
])

patch('iokit/Kernel/arm/LavenderM2Scaler.cpp', [
    ('''		sweet_surface_touch(d.s);
	}
out:
''', '''		sweet_surface_touch(d.s);
		lv_cam_path_note(1, d.s->id);   /* lavender DIAG (mk_campath.py) */
		if (pk != NULL) {
			lv_cam_path_note(1, pk->id);
		}
	}
out:
'''),
    ('''extern "C" int lv_fb_holds(SweetSurface *s);    /* SweetFramebuffer.cpp (mk_m2sshown.py) */
''', '''extern "C" int lv_fb_holds(SweetSurface *s);    /* SweetFramebuffer.cpp (mk_m2sshown.py) */
extern "C" void lv_cam_path_note(uint32_t what, uint32_t id);   /* lavender DIAG (mk_campath.py) */
'''),
])

patch('iokit/Kernel/arm/LavenderIsp.cpp', [
    ('''extern "C" uint64_t lv_cam_live_pa(void);       /* (mk_ispfast.py) the raw buffer's physical address */
''', '''extern "C" uint64_t lv_cam_live_pa(void);       /* (mk_ispfast.py) the raw buffer's physical address */
extern "C" void lv_cam_path_note(uint32_t what, uint32_t id);   /* lavender DIAG (mk_campath.py) */
'''),
    ('''		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
''', '''		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
		lv_cam_path_note(0, 0);         /* lavender DIAG (mk_campath.py) */
'''),
])
print('ok')
