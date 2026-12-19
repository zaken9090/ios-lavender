"""lavender DIAG: the order of events of a 60 frames/s preview (removed again after the test).
usage: python mk_tldiag.py XNU_TREE (after mk_m2slazy.py)"""
import sys
tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


F = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
patch(F, '''/* boot-arg sweetfb_nohold=1 (a test): frames on the panel are not marked in use */
''', '''/* DIAG (mk_tldiag.py) */
#define LV_TL_N 1600
static struct { uint64_t t; uint32_t v; char c; } lv_tl_ev[LV_TL_N];
static volatile SInt32 lv_tl_n = -1;
extern "C" void lv_tl(char c, uint32_t v);
extern "C" void
lv_tl(char c, uint32_t v)
{
	if (c == 'G') {
		(void)OSCompareAndSwap((UInt32)-1, 0, (volatile UInt32 *)&lv_tl_n);
		return;
	}
	if (lv_tl_n < 0 || lv_tl_n >= LV_TL_N) {
		return;
	}
	SInt32 i = OSIncrementAtomic(&lv_tl_n);
	if (i < LV_TL_N) {
		lv_tl_ev[i].t = mach_absolute_time();
		lv_tl_ev[i].v = v;
		lv_tl_ev[i].c = c;
	}
}
static void
lv_tl_dump(void)
{
	static int at;
	if (lv_tl_n < LV_TL_N || at >= LV_TL_N) {
		return;
	}
	char line[400];
	int p = 0;
	for (int k = 0; k < 16 && at < LV_TL_N; k++, at++) {
		uint64_t ns = 0;
		absolutetime_to_nanoseconds(lv_tl_ev[at].t - lv_tl_ev[0].t, &ns);
		p += snprintf(line + p, sizeof(line) - (size_t)p, " %c%u@%llu", lv_tl_ev[at].c, lv_tl_ev[at].v, ns / 1000);
	}
	IOLog("LVTL%s\\n", line);
}

/* boot-arg sweetfb_nohold=1 (a test): frames on the panel are not marked in use */
''')
patch(F, '''	sweet_fps_tick = now;
''', '''	sweet_fps_tick = now;
	lv_tl('T', 0);
	lv_tl_dump();
''')
patch(F, '''		out[0] = ++fFB->fSwapID;
''', '''		out[0] = ++fFB->fSwapID;
		lv_tl('B', 0);
''')
patch(F, '''		fFB->swap(rec);
		break;
''', '''		lv_tl('E', get32(rec, 0x104) << 24 | (get32(rec, 0x54) & 0xfff) << 12 | (get32(rec, 0x58) & 0xfff));
		fFB->swap(rec);
		lv_tl('R', 0);
		break;
''')
patch(F, '''		present(rec);
		/* lavender: sleep until''', '''		lv_tl('P', 0);
		present(rec);
		/* lavender: sleep until''')
patch(F, '''		sweet_fps_wait_ns += wns;
		IOLockLock(fLock);
''', '''		sweet_fps_wait_ns += wns;
		lv_tl('L', 0);
		IOLockLock(fLock);
''')
M = f'{tree}/iokit/Kernel/arm/LavenderM2Scaler.cpp'
patch(M, '''			bool shown = false;
''', '''			lv_tl('M', pk->id);
			bool shown = false;
''')
patch(M, '''extern "C" int lv_fb_holds(''', '''extern "C" void lv_tl(char c, uint32_t v);
extern "C" int lv_fb_holds(''')
I = f'{tree}/iokit/Kernel/arm/LavenderIsp.cpp'
patch(I, '''		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
''', '''		IOReturn r = isp_send_async(ref, a, two ? 5 : 4);         /* (mk_ispvideo.py) */
		if (fno == 1500) {
			lv_tl('G', 0);
		}
		lv_tl('I', fno);
''')
patch(I, '''extern "C" void lv_isp_start(void);
''', '''extern "C" void lv_isp_start(void);
extern "C" void lv_tl(char c, uint32_t v);
''')
patch(F, '''			if (z != NULL && z->gpuPool && z->width''', '''			if (z != NULL) {
				lv_tl('S', sid);
			}
			if (z != NULL && z->gpuPool && z->width''')
U = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
patch(U, '''	IOLockUnlock(fLock);
	if (odd && lv_use_told++ < 8) {''', '''	if (ref->surface->pixelFormat == 0x70343230u) {
		lv_tl(delta > 0 ? 'u' : 'd', id * 10 + (uint32_t)*global + category * 5);
	}
	IOLockUnlock(fLock);
	if (odd && lv_use_told++ < 8) {''')
patch(U, '''IOReturn
IOSurfaceRootUserClient::useCount(''', '''extern "C" void lv_tl(char c, uint32_t v);
IOReturn
IOSurfaceRootUserClient::useCount(''')
print("ok")
