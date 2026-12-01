"""lavender: lv:shot of a compressed (UBWC) frame - a linear copy made by eagl on request (patch 1220).

With eagl glscan=3 VIG0 fetches a UBWC surface (patch 1219): its memory is no picture the host can read.
When VIG0 fetches compressed, lv:shot no longer sends VIG0's memory at once:
  - it raises a request that the sysctl kern.lv_shot_wait hands to whoever waits on it (eagl's shot
    thread, userland/gpu/patch_scanshot.py: it blocks in that sysctl, up to 5 s at a time);
  - eagl copies the shown frame (GPU, into a linear IOSurface of its own) and sets the IOSurface value
    "lv-shot" on that surface: SweetSurface hands its memory to the shot (sweet_shot_ready());
  - the USB thread sends that memory, as it sent VIG0's ("@@LVSHOT w h stride bytes@@", the whole
    presented picture, 1125x2436); after 1.5 s without it, VIG0's memory as before (garbage).
The frame on the panel stays while the shot goes out (lv_shot_freeze, as before).

usage: python mk_shotubwc.py XNU_TREE   (after mk_scanubwc.py)
"""
import sys

tree = sys.argv[1]
NL = chr(92) + 'n'


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    open(path, 'w', newline='\n').write(s.replace(old, new))


usb = f'{tree}/bsd/dev/sweet_usb.c'
patch(usb, '''extern volatile int sweet_shot_busy;    /* lavender: mk_shotfreeze.py */
''', '''extern volatile int sweet_shot_busy;    /* lavender: mk_shotfreeze.py */
/* lavender (xnu/src/mk_shotubwc.py): a shot of a compressed frame (state used by the command handler) */
static volatile int lv_shot_want;
static volatile uint64_t lv_shot_pa;
static volatile uint32_t lv_shot_w, lv_shot_h, lv_shot_stride;
static uint64_t lv_shot_deadline;
extern volatile int sweet_vig0_ubwc;
''')
patch(usb, '''#include <sys/msgbuf.h>
''', '''#include <sys/msgbuf.h>
#include <sys/sysctl.h>                 /* lavender: kern.lv_shot_wait (xnu/src/mk_shotubwc.py) */
#include <sys/kernel.h>
''')

patch(usb, '''/* lavender: while a screenshot goes out the presenter shows no new frame (xnu/src/mk_shotfreeze.py) */
volatile int sweet_shot_busy;
''', '''/* lavender: while a screenshot goes out the presenter shows no new frame (xnu/src/mk_shotfreeze.py) */
volatile int sweet_shot_busy;

/*
 * lavender (xnu/src/mk_shotubwc.py): VIG0 fetches compressed (SweetFramebuffer, patch 1219) - a shot
 * then waits for eagl's linear copy: asked through kern.lv_shot_wait, handed in by sweet_shot_ready().
 */
volatile int sweet_vig0_ubwc;

void sweet_shot_ready(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);
void
sweet_shot_ready(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride)
{
	lv_shot_w = w;
	lv_shot_h = h;
	lv_shot_stride = stride;
	__asm__ volatile ("dmb ish" ::: "memory");
	lv_shot_pa = pa;
}

static int
lv_shot_wait_sysctl(__unused struct sysctl_oid *oidp, __unused void *arg1, __unused int arg2, struct sysctl_req *req)
{
	int v = 0;

	if (req->oldptr != USER_ADDR_NULL) {
		if (!lv_shot_want) {
			(void)tsleep((void *)&lv_shot_want, PCATCH, "lvshot", 5 * hz);
		}
		v = lv_shot_want;
		lv_shot_want = 0;
	}
	return SYSCTL_OUT(req, &v, sizeof(v));
}
SYSCTL_PROC(_kern, OID_AUTO, lv_shot_wait, CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_LOCKED | CTLFLAG_ANYBODY,
    0, 0, lv_shot_wait_sysctl, "I", "lavender: waits for an lv:shot of a compressed frame");
''')

patch(usb, '''	} else if (strcmp(cmd, "lv:shot") == 0) {
		ud.shot_pending = true;''', '''	} else if (strcmp(cmd, "lv:shot") == 0) {
		ud.shot_pending = true;
		if (sweet_vig0_ubwc) {          /* lavender (mk_shotubwc.py): eagl's linear copy first */
			lv_shot_pa = 0;
			nanoseconds_to_absolutetime(1500ull * 1000 * 1000, &lv_shot_deadline);
			lv_shot_deadline += mach_absolute_time();
			lv_shot_want = 1;
			wakeup((void *)&lv_shot_want);
		}''')

patch(usb, '''		unsigned int size = 0;
		ud.shot_pending = false;''', '''		unsigned int size = 0;
		/* lavender (mk_shotubwc.py): a compressed frame - wait for eagl's linear copy (1.5 s at most) */
		if (sweet_vig0_ubwc && lv_shot_pa == 0 && mach_absolute_time() < lv_shot_deadline) {
			return false;
		}
		ud.shot_pending = false;''')

patch(usb, '''		ud.shot_left = (uint64_t)ss * sh;
		uint32_t n = (uint32_t)snprintf((char *)(ud.dma + UD_TX), UD_BUF_MAX, "\\n@@LVSHOT %u %u %u %llu@@\\n",''', '''		if (sweet_vig0_ubwc && lv_shot_pa != 0) {
			ud.shot_pa = lv_shot_pa;        /* lavender (mk_shotubwc.py): eagl's linear copy */
			sw = lv_shot_w;
			sh = lv_shot_h;
			ss = lv_shot_stride;
			lv_shot_pa = 0;
		} else if (sweet_vig0_ubwc) {
			printf("LV USB: lv:shot of a compressed frame without a linear copy (no eagl shot thread?)\\n");
		}
		ud.shot_left = (uint64_t)ss * sh;
		uint32_t n = (uint32_t)snprintf((char *)(ud.dma + UD_TX), UD_BUF_MAX, "\\n@@LVSHOT %u %u %u %llu@@\\n",''')

fb = f'{tree}/iokit/Kernel/arm/SweetFramebuffer.cpp'
patch(fb, '''static bool lv_vig0_ubwc, lv_vig0_saved;
''', '''static bool lv_vig0_ubwc, lv_vig0_saved;
extern "C" volatile int sweet_vig0_ubwc;       /* bsd/dev/sweet_usb.c: lv:shot waits for a linear copy (mk_shotubwc.py) */
''')
patch(fb, '''	vig0[0x1c / 4] = 0;                     /* SSPP_SRC2_ADDR */
	lv_vig0_ubwc = false;''', '''	vig0[0x1c / 4] = 0;                     /* SSPP_SRC2_ADDR */
	lv_vig0_ubwc = false;
	sweet_vig0_ubwc = 0;''')
patch(fb, '''	lv_vig0_ubwc = true;
	fScanPhys = base + meta_size;''', '''	lv_vig0_ubwc = true;
	sweet_vig0_ubwc = 1;
	fScanPhys = base + meta_size;''')

ss = f'{tree}/iokit/Kernel/arm/SweetSurface.cpp'
patch(ss, '''#include <kern/clock.h>                 /* lavender: mk_contigbackoff.py */
''', '''#include <kern/clock.h>                 /* lavender: mk_contigbackoff.py */
extern "C" void sweet_shot_ready(uint64_t pa, uint32_t w, uint32_t h, uint32_t stride);      /* lavender: mk_shotubwc.py */
''')
patch(ss, '''			if (key->isEqualTo("lv-ubwc")) {                /* lavender: mk_scanubwc.py */
				OSNumber *u = OSDynamicCast(OSNumber, array->getObject(0));
				s->ubwc = u != NULL && u->unsigned32BitValue() != 0;
			}''', '''			if (key->isEqualTo("lv-ubwc")) {                /* lavender: mk_scanubwc.py */
				OSNumber *u = OSDynamicCast(OSNumber, array->getObject(0));
				s->ubwc = u != NULL && u->unsigned32BitValue() != 0;
			}
			if (key->isEqualTo("lv-shot") && s->scanoutPhys != 0) {      /* lavender: mk_shotubwc.py */
				sweet_shot_ready(s->scanoutPhys + s->offset, s->width, s->height, s->bytesPerRow);
			}''')
print('ok')
