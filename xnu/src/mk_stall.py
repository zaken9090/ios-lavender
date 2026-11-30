"""lavender: stall watchdog (patch 1211) - when the kernel stops (no panic, the USB log goes quiet, lv:fastboot
is not taken: run mc7, 2026-11-30, mixed phase C with lv_mix_kpref=2), keep where every CPU was and reboot
into fastboot by itself, so the phone needs no hand and the next boot tells what happened.

  - The metrics thread (LavenderMetrics.cpp, one LVM line a second) is the heartbeat (lv_stall_beat_now).
  - Every timer interrupt (sleh.c, the virtual timer branch) records on its CPU: interrupted PC, LR, FP, SP,
    CPSR, thread, time. When the beat is older than lv_stall seconds, seen so by ticks for 3 s in a row (after
    a sleep the beat comes back within a second), the first CPU to see it fires: the other CPUs add a frame-
    pointer backtrace of what they interrupted at their next tick (a CPU that takes no ticks keeps its last
    record and an old tick time: the one running with interrupts off), the firing CPU waits 300 ms, writes
    header + CPU records + the last ~60 KB of the kernel message buffer to the stock pstore region
    (0xA0000000 + 4 MB, DT reserved, outside iOS RAM and the GPU pool; this dump at 0xA03F0000, 64 KB), then
    restarts into the bootloader as lv:fastboot does (PON reason BOOTLOADER, PS_HOLD warm reset; the SPMI
    channel and registers are mapped beforehand, the SPMI lock is waited for up to 50 ms but not taken: the
    system is dead by then). A warm reset keeps DDR.
  - At the next boot (USB log start) a dump with the magic is printed as "LVSTALL ..." lines (kernel slide of
    that boot, per CPU: tick age, pc, lr, sp, cpsr, thread, backtrace) and "LVSTALL log| ..." lines, then
    cleared.

A panic (debug.c panic_trap_to_debugger: silent on this phone once the early console is gone) takes the same
way at once, with its message and a frame-pointer backtrace ("LVSTALL: it was a PANIC ...").

Boot-args: lv_stall=N (seconds without the metrics thread, default 0 = off), lv_stall_test=N (stop the beat
N s after boot: tests the whole path). Lines: "LVSTALL: armed ...", "LVSTALL: last boot stalled ...".

usage: python mk_stall.py XNU_TREE
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


u = f'{tree}/bsd/dev/sweet_usb.c'
patch(u, '''#include <kern/locks.h>
''', '''#include <kern/locks.h>
#include <kern/cpu_number.h>
#include <sys/msgbuf.h>
''')
patch(u, '''	static vm_offset_t maps[2][512];
	vm_offset_t ch = maps[write][channel];''', '''	vm_offset_t (*maps)[512] = spmi_maps;   /* lavender (mk_stall.py): file scope, mapped ahead for the stall path */
	vm_offset_t ch = maps[write][channel];''')
patch(u, '''static vm_offset_t spmi_cnfg_map;
''', '''static vm_offset_t spmi_cnfg_map;
static vm_offset_t spmi_maps[2][512];       /* per channel: [0] observer (read), [1] channel (write) */
static volatile uint32_t lv_spmi_busy;      /* lavender (mk_stall.py): the SPMI lock is held */
''')
patch(u, '''	lck_mtx_lock(&lv_spmi_mtx);
}''', '''	lck_mtx_lock(&lv_spmi_mtx);
	lv_spmi_busy = 1;
}''')
patch(u, '''	lck_mtx_unlock(&lv_spmi_mtx);
}''', '''	lv_spmi_busy = 0;
	lck_mtx_unlock(&lv_spmi_mtx);
}''')
patch(u, '''	printf("LV USB: running (DSTS 0x%08x after %d ms), DMA at 0x%llx\\n", dwc_rd(DSTS), i, ud.dma_pa);
''', '''	printf("LV USB: running (DSTS 0x%08x after %d ms), DMA at 0x%llx\\n", dwc_rd(DSTS), i, ud.dma_pa);
	lv_stall_prepare();     /* lavender (mk_stall.py) */
''')
patch(u, '''static int
spmi_channel(unsigned peripheral)
{''', '''static void lv_stall_prepare(void);    /* lavender (mk_stall.py) */

static int
spmi_channel(unsigned peripheral)
{''')

s = open(u, newline='').read()
s += r'''
/*
 * lavender (mk_stall.py): stall watchdog. The metrics thread beats; timer interrupts record each CPU; a beat
 * older than lv_stall s -> CPU records + kernel log tail to pstore RAM, restart into the bootloader.
 */
#define LV_STALL_PA     0xA03F0000ull           /* the last 64 KB of the stock pstore region (0xA0000000, 4 MB) */
#define LV_STALL_SIZE   0x10000u
#define LV_STALL_MAGIC  0x324c4c4154535f4cull   /* "L_STALL2" */
#define LV_STALL_CPUS   8
#define LV_STALL_FRAMES 14

struct lv_stall_cpu {
	uint64_t tick, pc, lr, fp, sp, cpsr, thread;
	uint64_t frames[LV_STALL_FRAMES];
	uint32_t nframes, done;
};
struct lv_stall_hdr {
	uint64_t magic, now, beat_age_ms, fired_cpu, slide, log_len;
	struct lv_stall_cpu cpu[LV_STALL_CPUS];
	uint64_t panic_bt[16];
	uint32_t panic_nbt, panicked;
	char panic[640];
};

extern vm_offset_t vm_kernel_slide;
uint32_t lv_stall_on;                   /* lv_stall: seconds; sleh.c looks at it on every timer tick */
static uint32_t lv_stall_test;
static uint64_t lv_stall_thr, lv_stall_hold, lv_stall_beat, lv_stall_seen, lv_stall_boot;
static uint32_t lv_stall_fired;
static struct lv_stall_cpu lv_stall_rec[LV_STALL_CPUS];
static struct lv_stall_hdr lv_stall_h;
static vm_offset_t lv_stall_map, lv_stall_ps;
static int lv_stall_ch = -1;

void lv_stall_beat_now(void);
void lv_stall_tick(uint64_t pc, uint64_t lr, uint64_t fp, uint64_t sp, uint64_t cpsr, uint64_t th, uint64_t lo, uint64_t hi);

void
lv_stall_beat_now(void)
{
	uint64_t now = mach_absolute_time();
	if (lv_stall_test != 0) {
		uint64_t ns;
		absolutetime_to_nanoseconds(now - lv_stall_boot, &ns);
		if (ns > (uint64_t)lv_stall_test * NSEC_PER_SEC) {
			return;                 /* lv_stall_test: the beat stops */
		}
	}
	lv_stall_beat = now;
}

static void
lv_stall_walk(struct lv_stall_cpu *r, uint64_t fp, uint64_t lo, uint64_t hi)
{
	r->nframes = 0;
	if ((r->cpsr & 0xc) == 0) {
		return;                         /* interrupted at EL0 */
	}
	while (r->nframes < LV_STALL_FRAMES && fp >= lo && fp + 16 <= hi && (fp & 7) == 0) {
		const uint64_t *f = (const uint64_t *)fp;
		r->frames[r->nframes++] = f[1];
		if (f[0] <= fp) {
			break;
		}
		fp = f[0];
	}
}

static int
lv_stall_upd(unsigned addr, uint8_t mask, uint8_t bits)
{
	uint8_t v = 0;
	int r = spmi_byte_bus(false, addr, &v);
	if (r == 0) {
		v = (uint8_t)((v & ~mask) | bits);
		r = spmi_byte_bus(true, addr, &v);
	}
	return r;
}

static void
lv_stall_fire(int c, uint64_t age)
{
	uint64_t t0 = mach_absolute_time(), wait, ms;
	nanoseconds_to_absolutetime(300 * NSEC_PER_MSEC, &wait);
	while (mach_absolute_time() - t0 < wait) {
	}
	struct lv_stall_hdr *h = &lv_stall_h;
	absolutetime_to_nanoseconds(age, &ms);
	h->magic = 0;
	h->now = mach_absolute_time();
	h->beat_age_ms = ms / 1000000;
	h->fired_cpu = (uint64_t)c;
	h->slide = vm_kernel_slide;
	for (int i = 0; i < LV_STALL_CPUS; i++) {
		h->cpu[i] = lv_stall_rec[i];
	}
	volatile uint8_t *d = (volatile uint8_t *)lv_stall_map;
	uint32_t room = LV_STALL_SIZE - (uint32_t)sizeof(*h), len = 0;
	struct msgbuf *mb = msgbufp;
	if (mb != NULL && mb->msg_magic == MSG_MAGIC && mb->msg_size > 0 && mb->msg_bufc != NULL) {
		uint32_t size = (uint32_t)mb->msg_size, x = (uint32_t)mb->msg_bufx % size;
		len = size < room ? size : room;
		uint32_t at = (x + size - len) % size;
		for (uint32_t i = 0; i < len; i++) {
			d[sizeof(*h) + i] = (uint8_t)mb->msg_bufc[(at + i) % size];
		}
	}
	h->log_len = len;
	const uint8_t *hs = (const uint8_t *)h;
	for (uint32_t i = 8; i < sizeof(*h); i++) {
		d[i] = hs[i];
	}
	__asm__ volatile ("dsb sy" ::: "memory");
	uint64_t m = LV_STALL_MAGIC;
	for (uint32_t i = 0; i < 8; i++) {
		d[i] = ((const uint8_t *)&m)[i];
	}
	__asm__ volatile ("dsb sy" ::: "memory");

	/* as ud_reboot_bootloader(), without the SPMI lock (its holder may be the stuck one) */
	for (int i = 0; i < 50000 && lv_spmi_busy; i++) {
		delay(1);
	}
	int r = lv_stall_ch >= 0 ? lv_stall_upd(PON_SOFT_RB_SPARE, 0xfe, (uint8_t)(PON_REASON_BOOTLOADER << 1)) : -1;
	if (r == 0) {
		r = lv_stall_upd(PON_PS_HOLD_RST_CTL2, 0x80, 0);
		delay(500);
	}
	if (r == 0) {
		r = lv_stall_upd(PON_PS_HOLD_RST_CTL, 0x0f, 1);
	}
	if (r == 0) {
		r = lv_stall_upd(PON_PS_HOLD_RST_CTL2, 0x80, 0x80);
		delay(500);
	}
	if (r == 0 && lv_stall_ps != 0) {
		*(volatile uint32_t *)lv_stall_ps = 0;
		__asm__ volatile ("dsb sy" ::: "memory");
		delay(2000000);
	}
	ud_system_reset();
}

/* sleh.c: the virtual timer interrupt, interrupts off */
void
lv_stall_tick(uint64_t pc, uint64_t lr, uint64_t fp, uint64_t sp, uint64_t cpsr, uint64_t th, uint64_t lo, uint64_t hi)
{
	int c = cpu_number();
	if (c < 0 || c >= LV_STALL_CPUS) {
		return;
	}
	uint64_t now = mach_absolute_time();
	struct lv_stall_cpu *r = &lv_stall_rec[c];
	if (__atomic_load_n(&lv_stall_fired, __ATOMIC_ACQUIRE) != 0) {
		if (!r->done) {
			r->tick = now;
			r->pc = pc;
			r->lr = lr;
			r->fp = fp;
			r->sp = sp;
			r->cpsr = cpsr;
			r->thread = th;
			lv_stall_walk(r, fp, lo, hi);
			r->done = 1;
		}
		return;
	}
	r->tick = now;
	r->pc = pc;
	r->lr = lr;
	r->fp = fp;
	r->sp = sp;
	r->cpsr = cpsr;
	r->thread = th;
	uint64_t beat = lv_stall_beat;
	if (beat == 0 || now < beat || now - beat < lv_stall_thr) {
		lv_stall_seen = 0;
		return;
	}
	uint64_t seen = lv_stall_seen;
	if (seen == 0 || now < seen) {
		lv_stall_seen = now;
		return;
	}
	if (now - seen < lv_stall_hold) {
		return;
	}
	uint32_t zero = 0;
	if (!__atomic_compare_exchange_n(&lv_stall_fired, &zero, 1, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
		return;
	}
	lv_stall_h.panicked = 0;
	lv_stall_walk(r, fp, lo, hi);
	r->done = 1;
	lv_stall_fire(c, now - beat);
}

/*
 * debug.c panic_trap_to_debugger(): once the early console is gone a panic is silent on this phone and the
 * CPUs stop (no ticks: the stall path above never fires). With lv_stall on: the message, this CPU's frame-
 * pointer chain, the CPU records and the log tail go to pstore RAM, then the restart into fastboot.
 */
void lv_stall_panic(const char *fmt, va_list *args);
void
lv_stall_panic(const char *fmt, va_list *args)
{
	struct lv_stall_hdr *h = &lv_stall_h;
	uint32_t zero = 0;

	if (lv_stall_on == 0 || lv_stall_map == 0 ||
	    !__atomic_compare_exchange_n(&lv_stall_fired, &zero, 1, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
		return;
	}
	if (fmt != NULL && args != NULL) {
		va_list copy;
		va_copy(copy, *args);
		vsnprintf(h->panic, sizeof(h->panic), fmt, copy);
		va_end(copy);
	}
	h->panicked = 1;
	h->panic_nbt = 0;
	uint64_t fp = (uint64_t)__builtin_frame_address(0), start = fp;
	while (h->panic_nbt < 16 && fp != 0 && (fp & 7) == 0 && fp >= start && fp - start < 0x10000) {
		const uint64_t *f = (const uint64_t *)fp;
		h->panic_bt[h->panic_nbt++] = f[1];
		if (f[0] <= fp) {
			break;
		}
		fp = f[0];
	}
	int c = cpu_number();
	if (c >= 0 && c < LV_STALL_CPUS) {
		lv_stall_rec[c].done = 1;
	}
	lv_stall_fire(c, 0);
}

/* the last boot's dump, if any: printed and cleared */
static void
lv_stall_report(void)
{
	volatile uint8_t *d = (volatile uint8_t *)lv_stall_map;
	struct lv_stall_hdr *h = &lv_stall_h;
	uint8_t *hs = (uint8_t *)h;
	for (uint32_t i = 0; i < sizeof(*h); i++) {
		hs[i] = d[i];
	}
	if (h->magic != LV_STALL_MAGIC) {
		printf("LVSTALL: no dump from the last boot\n");
		return;
	}
	printf("LVSTALL: last boot stalled: metrics silent %llu ms, seen by cpu%llu, kernel slide 0x%llx, log %llu bytes\n",
	    h->beat_age_ms, h->fired_cpu, h->slide, h->log_len);
	for (int i = 0; i < LV_STALL_CPUS; i++) {
		struct lv_stall_cpu *r = &h->cpu[i];
		if (r->tick == 0) {
			continue;
		}
		char bt[7 * 19 + 1];
		uint64_t ago = 0;
		if (h->now >= r->tick) {
			absolutetime_to_nanoseconds(h->now - r->tick, &ago);
		}
		printf("LVSTALL cpu%d: tick -%llu ms%s pc 0x%llx lr 0x%llx sp 0x%llx cpsr 0x%llx thread 0x%llx frames %u\n", i,
		    ago / 1000000, r->done ? " (after)" : "", r->pc, r->lr, r->sp, r->cpsr, r->thread, r->nframes);
		for (uint32_t f0 = 0; f0 < r->nframes && f0 < LV_STALL_FRAMES; f0 += 7) {
			int n = 0;
			bt[0] = 0;
			for (uint32_t f = f0; f < f0 + 7 && f < r->nframes && f < LV_STALL_FRAMES; f++) {
				n += snprintf(bt + n, sizeof(bt) - (size_t)n, " 0x%llx", r->frames[f]);
			}
			printf("LVSTALL cpu%d bt:%s\n", i, bt);
		}
	}
	if (h->panicked) {
		h->panic[sizeof(h->panic) - 1] = 0;
		printf("LVSTALL: it was a PANIC (cpu%llu): %s\n", h->fired_cpu, h->panic);
		for (uint32_t f = 0; f < h->panic_nbt && f < 16; f++) {
			printf("LVSTALL panic bt %u: 0x%llx\n", f, h->panic_bt[f]);
		}
	}
	uint32_t len = h->log_len <= LV_STALL_SIZE - sizeof(*h) ? (uint32_t)h->log_len : 0;
	char line[200];
	uint32_t k = 0;
	for (uint32_t i = 0; i < len; i++) {
		char ch = (char)d[sizeof(*h) + i];
		if (ch == '\n' || k == sizeof(line) - 1) {
			line[k] = 0;
			printf("LVSTALL log| %s\n", line);
			k = 0;
			if (ch == '\n') {
				continue;
			}
		}
		if (ch != 0) {
			line[k++] = ch;
		}
	}
	for (uint32_t i = 0; i < 8; i++) {
		d[i] = 0;
	}
	__asm__ volatile ("dsb sy" ::: "memory");
	printf("LVSTALL: end of the last boot's dump\n");
}

static void
lv_stall_prepare(void)
{
	uint32_t s = 0;

	lv_stall_boot = mach_absolute_time();
	lv_stall_map = ml_io_map(LV_STALL_PA, LV_STALL_SIZE);
	if (lv_stall_map == 0) {
		return;
	}
	lv_stall_report();
	(void)PE_parse_boot_argn("lv_stall", &s, sizeof(s));
	(void)PE_parse_boot_argn("lv_stall_test", &lv_stall_test, sizeof(lv_stall_test));
	if (s == 0) {
		return;
	}
	lv_spmi_lock();
	lv_stall_ch = spmi_channel(PON_SOFT_RB_SPARE >> 8);
	if (lv_stall_ch >= 0) {
		if (spmi_maps[0][lv_stall_ch] == 0) {
			spmi_maps[0][lv_stall_ch] = ml_io_map(SPMI_OBSRVR_PA + 0x8000u * (uint32_t)lv_stall_ch, 0x1000);
		}
		if (spmi_maps[1][lv_stall_ch] == 0) {
			spmi_maps[1][lv_stall_ch] = ml_io_map(SPMI_CHNLS_PA + 0x8000u * (uint32_t)lv_stall_ch, 0x1000);
		}
		if (spmi_maps[0][lv_stall_ch] == 0 || spmi_maps[1][lv_stall_ch] == 0) {
			lv_stall_ch = -1;
		}
	}
	lv_spmi_unlock();
	lv_stall_ps = ml_io_map(PS_HOLD_PA, 0x1000);
	nanoseconds_to_absolutetime((uint64_t)s * NSEC_PER_SEC, &lv_stall_thr);
	nanoseconds_to_absolutetime(3 * NSEC_PER_SEC, &lv_stall_hold);
	lv_stall_on = s;
	printf("LVSTALL: armed: %u s without the metrics thread -> CPU records + log to 0x%llx, restart into fastboot (SPMI channel %d)%s\n",
	    s, LV_STALL_PA, lv_stall_ch, lv_stall_test ? " - TEST: the beat stops" : "");
}
'''
open(u, 'w', newline='\n').write(s)

sl = f'{tree}/osfmk/arm64/sleh.c'
patch(sl, '''		rtclock_intr(TRUE);
		INTERRUPT_MASKED_DEBUG_END();
		__builtin_arm_wsr64("ICC_EOIR1_EL1", iar);''', '''		rtclock_intr(TRUE);
		INTERRUPT_MASKED_DEBUG_END();
		if (__improbable(lv_stall_on != 0)) {   /* lavender (mk_stall.py): where this CPU was */
			thread_t lv_th = current_thread();
			uint64_t lv_lo = lv_th != THREAD_NULL ? (uint64_t)lv_th->kernel_stack : 0;
			lv_stall_tick(get_saved_state_pc(state), get_saved_state_lr(state), get_saved_state_fp(state),
			    get_saved_state_sp(state), get_saved_state_cpsr(state), (uint64_t)lv_th, lv_lo, lv_lo + kernel_stack_size);
		}
		__builtin_arm_wsr64("ICC_EOIR1_EL1", iar);''')
patch(sl, '''
void
sleh_irq(arm_saved_state_t *state)
{''', '''
extern uint32_t lv_stall_on;            /* lavender (mk_stall.py): bsd/dev/sweet_usb.c */
extern void lv_stall_tick(uint64_t pc, uint64_t lr, uint64_t fp, uint64_t sp, uint64_t cpsr, uint64_t th, uint64_t lo, uint64_t hi);

void
sleh_irq(arm_saved_state_t *state)
{''')

dbg = f'{tree}/osfmk/kern/debug.c'
patch(dbg, '''	sweet_early_panic(panic_format_str, panic_args);
#endif
''', '''	sweet_early_panic(panic_format_str, panic_args);
	{
		extern void lv_stall_panic(const char *fmt, va_list *args);    /* lavender (mk_stall.py): bsd/dev/sweet_usb.c */
		lv_stall_panic(panic_format_str, panic_args);
	}
#endif
''')

mt = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(mt, '''	for (;;) {
		uint64_t now = mach_absolute_time(), ns = 0;''', '''	for (;;) {
		lv_stall_beat_now();                    /* lavender (mk_stall.py): the stall watchdog's heartbeat */
		uint64_t now = mach_absolute_time(), ns = 0;''')
patch(mt, '''#include <pexpert/pexpert.h>
''', '''#include <pexpert/pexpert.h>
extern "C" void lv_stall_beat_now(void);        /* lavender (mk_stall.py): bsd/dev/sweet_usb.c */
''')
print('ok')
