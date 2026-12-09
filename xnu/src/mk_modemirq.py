"""lavender: the modem / Wi-Fi watch loop sleeps until an interrupt instead of polling every millisecond (patch 1340).

modem_watch() looked at the GLINK FIFO and the WLAN copy engines every 1 ms while anything had moved in the
last 500 ms and every 8 ms otherwise; joined to an access point a few frames a second arrive, so in idle it
ran ~1000 times a second (kernel_task 4 % of a Gold core with the screen off, run pn2).

Now, 30 s after the modem's start:
  - SPI 452 (glink-smem-native-xprt-modem, a pulse: edge) and the copy-engine lines of the engines with
    HOST_IE (mk_wlanceidle.py: 0-3, 9-11 = SPI 413-416, 423-425; level) wake the loop;
  - a copy-engine line stays up until the loop has cleared HOST_IS, so its handler masks the line at the GIC
    and the loop turns it on again after the engines were served;
  - mw_kick() wakes it for what iOS asks: a frame to send, a scan, a join, a raw command;
  - after anything moved the loop still polls every 1 ms for lv_modem_irq_hold ms (default 30), then waits
    up to lv_modem_irq_ms (default 100) for an interrupt or a kick;
  - the loop's clock (g_ms) follows real time from then on (it used to count requested sleeps);
  - a line that is up although its engine had nothing (run mk1: 17058 interrupts in the second of a join;
    a send's "copy complete" that came after the poll had seen the index move) gets its HOST_IS cleared,
    and such a turn sleeps 1 ms like the old poll instead of waiting on the line at once. More than 500 such
    interrupts a second for 5 seconds, or 20000 interrupts in a second: the lines are turned off and the
    loop polls as before. The lines "modem irq:" give the counts by engine.
lv_modem_irq=0: as before. A line "modem irq:" with the counts every 60 s.

sleh.c gets a small table of such SPIs (lv_spin_set / lv_spin_on), pe_fiq.c the edge variant of lv_gic_spi.

usage: python mk_modemirq.py XNU_TREE   (after mk_logowake.py)
"""
import sys

tree = sys.argv[1]


def patch(path, subs):
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/pexpert/arm/pe_fiq.c', [('''#endif /* SWEET */

static vm_offset_t
find_gicr_pe_base()
''', '''
/* lavender (mk_modemirq.py): the same for a pulse (the APCS IPC lines): edge-triggered, nothing pending at the start */
bool lv_gic_spi_edge(uint32_t intid, uint64_t mpidr);
bool
lv_gic_spi_edge(uint32_t intid, uint64_t mpidr)
{
	uint32_t word = intid / 32, bit = 1u << (intid % 32);

	if (!lv_gic_spi(intid, mpidr, true)) {
		return false;
	}
	gicd_write32(0x180 + 4 * word, bit);                            /* off while the trigger changes */
	uint32_t cfg = 0xC00 + 4 * (intid / 16);
	gicd_write32(cfg, gicd_read32(cfg) | (2u << (2 * (intid % 16))));       /* GICD_ICFGR: edge */
	gicd_write32(0x280 + 4 * word, bit);                            /* GICD_ICPENDR */
	gicd_write32(0x100 + 4 * word, bit);                            /* GICD_ISENABLER */
	return true;
}
#endif /* SWEET */

static vm_offset_t
find_gicr_pe_base()
''')])

patch(f'{tree}/osfmk/arm64/sleh.c', [('''extern void lv_stall_tick(uint64_t pc, uint64_t lr, uint64_t fp, uint64_t sp, uint64_t cpsr, uint64_t th, uint64_t lo, uint64_t hi);
''', '''/* lavender (mk_modemirq.py): more SPIs handled in the kernel itself (modem GLINK, the WLAN copy engines), to the boot CPU */
#define LV_SPIN 12
static struct {
	uint32_t intid;
	void (*fn)(uint32_t);
	bool edge;
} lv_spin[LV_SPIN];
extern bool lv_gic_spi_edge(uint32_t intid, uint64_t mpidr);
bool lv_spin_set(uint32_t intid, void (*fn)(uint32_t), bool edge);
bool lv_spin_on(uint32_t intid);

static uint64_t
lv_spin_mpidr(void)
{
	const ml_topology_info_t *topo = ml_get_topology_info();
	return topo != NULL && topo->boot_cpu != NULL ? topo->boot_cpu->phys_id : 0;
}

/* on (again): after the handler masked a level line */
bool
lv_spin_on(uint32_t intid)
{
	for (int i = 0; i < LV_SPIN; i++) {
		if (lv_spin[i].intid == intid && lv_spin[i].fn != NULL) {
			return lv_spin[i].edge ? lv_gic_spi_edge(intid, lv_spin_mpidr()) : lv_gic_spi(intid, lv_spin_mpidr(), true);
		}
	}
	return false;
}

/* fn NULL = off */
bool
lv_spin_set(uint32_t intid, void (*fn)(uint32_t), bool edge)
{
	int slot = -1;
	for (int i = 0; i < LV_SPIN; i++) {
		if (lv_spin[i].intid == intid) {
			slot = i;
			break;
		}
		if (slot < 0 && lv_spin[i].intid == 0) {
			slot = i;
		}
	}
	if (slot < 0 || intid == 0) {
		return false;
	}
	if (fn == NULL) {
		bool ok = lv_spin[slot].intid == intid && lv_gic_spi(intid, 0, false);
		lv_spin[slot].intid = 0;
		lv_spin[slot].fn = NULL;
		return ok;
	}
	lv_spin[slot].fn = fn;
	lv_spin[slot].edge = edge;
	lv_spin[slot].intid = intid;
	__builtin_arm_dmb(0xb);                 /* (DMB ISH: the handler is seen before the SPI is on) */
	if (!lv_spin_on(intid)) {
		lv_spin[slot].intid = 0;
		lv_spin[slot].fn = NULL;
		return false;
	}
	return true;
}

static bool
lv_spin_run(uint32_t intid)
{
	for (int i = 0; i < LV_SPIN; i++) {
		if (lv_spin[i].intid == intid && lv_spin[i].fn != NULL) {
			lv_spin[i].fn(intid);
			return true;
		}
	}
	return false;
}

static bool
lv_spin_has(uint32_t intid)
{
	for (int i = 0; i < LV_SPIN; i++) {
		if (lv_spin[i].intid == intid && lv_spin[i].fn != NULL) {
			return true;
		}
	}
	return false;
}
extern void lv_stall_tick(uint64_t pc, uint64_t lr, uint64_t fp, uint64_t sp, uint64_t cpsr, uint64_t th, uint64_t lo, uint64_t hi);
'''), ('''		lv_spi2_fn();                           /* lavender: mk_venusirq.py */
		__builtin_arm_wsr64("ICC_EOIR1_EL1", iar);
	} else {
''', '''		lv_spi2_fn();                           /* lavender: mk_venusirq.py */
		__builtin_arm_wsr64("ICC_EOIR1_EL1", iar);
	} else if (intid >= 32 && lv_spin_has(intid)) {
		sleh_interrupt_handler_prologue(state, DBG_INTR_TYPE_OTHER);
		(void)lv_spin_run(intid);               /* lavender: mk_modemirq.py */
		__builtin_arm_wsr64("ICC_EOIR1_EL1", iar);
	} else {
''')])

patch(f'{tree}/iokit/Kernel/arm/TopazModem.cpp', [('''#include <kern/thread.h>
''', '''#include <kern/thread.h>
#include <kern/clock.h>
#include <kern/sched_prim.h>
'''), ('''static void radio_poll(unsigned ms);
''', '''static void radio_poll(unsigned ms);

/* lavender (mk_modemirq.py): the watch loop sleeps until an interrupt (modem GLINK, WLAN copy engines) or a kick */
extern "C" bool lv_spin_set(uint32_t intid, void (*fn)(uint32_t), bool edge);  /* osfmk/arm64/sleh.c */
extern "C" bool lv_spin_on(uint32_t intid);
extern "C" bool lv_gic_spi(uint32_t intid, uint64_t mpidr, bool on);           /* pexpert/arm/pe_fiq.c */
#define MW_GLINK_INTID      (32 + 452)          /* glink-smem-native-xprt-modem */
#define MW_CE_ENGINES       0xE0Fu              /* the engines with HOST_IE (mk_wlanceidle.py) */
static uint32_t mw_ce_intid(uint32_t c) { return 32 + 413 + c + (c >= 6 ? 1 : 0); }
static int mw_ev;
static volatile UInt32 mw_pending, mw_ce_masked;
static bool mw_on, mw_tried;
static uint32_t mw_glink_irqs, mw_ce_irqs, mw_kicks, mw_waits, mw_idle = 100, mw_hold = 30;
static uint64_t mw_t0;
static uint32_t mw_ms0, mw_say_ms, mw_win_ms, mw_win_irqs, mw_win_idle, mw_bad_secs;
static uint32_t mw_ce_n[12], mw_idle_n[12], mw_idle_irqs;      /* by engine: interrupts, and those with nothing to take */
static uint32_t ce_idle_mode(void);
static void ce_is_clear(uint32_t c);

/* something for the loop from another thread: a frame to send, a scan, a join */
static void
mw_kick(void)
{
	if (mw_on) {
		mw_kicks++;
		mw_pending = 1;
		thread_wakeup_prim((event_t)&mw_ev, FALSE, THREAD_AWAKENED);
	}
}

/* interrupts off, on the boot CPU */
static void
mw_irq(uint32_t intid)
{
	if (intid == MW_GLINK_INTID) {
		mw_glink_irqs++;
	} else {
		/* a level line, up until the loop clears HOST_IS: masked here, on again after the engines were served */
		uint32_t o = intid - 32 - 413, c = o > 6 ? o - 1 : o;
		(void)lv_gic_spi(intid, 0, false);
		(void)OSBitOrAtomic(1u << c, &mw_ce_masked);
		mw_ce_irqs++;
		mw_ce_n[c < 12 ? c : 0]++;
	}
	mw_pending = 1;
	thread_wakeup_prim((event_t)&mw_ev, FALSE, THREAD_AWAKENED);
}

static void
mw_stop(void)
{
	(void)lv_spin_set(MW_GLINK_INTID, NULL, false);
	for (uint32_t c = 0; c < 12; c++) {
		if (MW_CE_ENGINES >> c & 1) {
			(void)lv_spin_set(mw_ce_intid(c), NULL, false);
		}
	}
	mw_on = false;
}

static void
mw_start(unsigned ms)
{
	uint32_t want = 1;
	mw_tried = true;
	(void)PE_parse_boot_argn("lv_modem_irq", &want, sizeof(want));
	(void)PE_parse_boot_argn("lv_modem_irq_ms", &mw_idle, sizeof(mw_idle));
	(void)PE_parse_boot_argn("lv_modem_irq_hold", &mw_hold, sizeof(mw_hold));
	mw_idle = mw_idle < 2 ? 2 : mw_idle > 1000 ? 1000 : mw_idle;
	if (want == 0 || (ce_idle_mode() & 4) == 0) {
		LOG("t=%u ms: modem irq: off (lv_modem_irq %u, lv_wlan_ceidle %u): the loop polls", ms, want, ce_idle_mode());
		return;
	}
	bool ok = lv_spin_set(MW_GLINK_INTID, mw_irq, true);
	for (uint32_t c = 0; ok && c < 12; c++) {
		if (MW_CE_ENGINES >> c & 1) {
			ok = lv_spin_set(mw_ce_intid(c), mw_irq, false);
		}
	}
	if (!ok) {
		mw_stop();
		LOG("t=%u ms: modem irq: no GIC lines: the loop polls", ms);
		return;
	}
	mw_t0 = mach_absolute_time();
	mw_ms0 = ms;
	mw_say_ms = ms + 60000;
	mw_win_ms = ms;
	mw_on = true;
	LOG("t=%u ms: modem irq: the loop waits for SPI 452 (GLINK) and the copy engines' lines, %u ms at most, %u ms of polling after work",
	    ms, mw_idle, mw_hold);
}

/* up to msec, less if an interrupt or a kick comes; the wait first, then the flag (the handler takes no lock) */
static void
mw_wait(uint32_t msec)
{
	uint64_t dl;
	clock_interval_to_deadline(msec, kMillisecondScale, &dl);
	(void)assert_wait_deadline((event_t)&mw_ev, THREAD_UNINT, dl);
	if (mw_pending != 0) {
		(void)clear_wait(current_thread(), THREAD_AWAKENED);
	} else {
		mw_waits++;
		(void)thread_block(THREAD_CONTINUE_NULL);
	}
	mw_pending = 0;
}

/* the end of one turn of modem_watch(): returns how many ms went by */
static uint32_t
mw_turn(unsigned ms, uint32_t quiet, uint32_t *wait_ms)
{
	uint32_t m = OSBitAndAtomic(0, &mw_ce_masked);
	/* a line was up and nothing moved in this turn: not waited on at once again (it may still be up) */
	const bool nothing = m != 0 && quiet != 0;
	for (uint32_t c = 0; m != 0 && c < 12; c++) {
		if (m >> c & 1) {
			if (nothing) {
				/* a send's "copy complete" can come after the poll has seen its index move (runs mk1, pr2:
				 * engine 3 up for a second and more): HOST_IS is cleared here, the indices lose nothing */
				ce_is_clear(c);
				mw_idle_n[c]++;
				mw_idle_irqs++;
			}
			(void)lv_spin_on(mw_ce_intid(c));
		}
	}
	uint32_t w = (quiet >= mw_hold && !nothing) ? mw_idle : 1;
	*wait_ms = w;
	if (w > 1) {
		mw_wait(w);
	} else {
		IOSleep(1);
	}
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time() - mw_t0, &ns);
	uint32_t now = mw_ms0 + (uint32_t)(ns / 1000000);
	if (now >= mw_win_ms + 1000) {
		uint32_t irqs = mw_glink_irqs + mw_ce_irqs, idle = mw_idle_irqs - mw_win_idle;
		const bool was_bad = mw_bad_secs != 0;
		mw_bad_secs = idle > 500 ? mw_bad_secs + 1 : 0;
		if (irqs - mw_win_irqs > 20000 || mw_bad_secs >= 5) {
			mw_stop();
			LOG("t=%u ms: modem irq: %u interrupts in a second, %u with nothing to take (%u s so): the lines are off, the loop polls",
			    now, irqs - mw_win_irqs, idle, mw_bad_secs);
			mw_say_ms = now;
		} else if (mw_bad_secs != 0 && !was_bad) {
			LOG("t=%u ms: modem irq: %u interrupts in a second with nothing to take", now, idle);
			mw_say_ms = now;
		}
		mw_win_irqs = irqs;
		mw_win_idle = mw_idle_irqs;
		mw_win_ms = now;
	}
	if (now >= mw_say_ms) {
		mw_say_ms = now + 60000;
		LOG("t=%u ms: modem irq: glink %u, copy engines %u, kicks %u, waits %u | by engine 0-3, 9-11: %u %u %u %u %u %u %u | "
		    "nothing to take: %u %u %u %u %u %u %u", now, mw_glink_irqs, mw_ce_irqs, mw_kicks, mw_waits,
		    mw_ce_n[0], mw_ce_n[1], mw_ce_n[2], mw_ce_n[3], mw_ce_n[9], mw_ce_n[10], mw_ce_n[11],
		    mw_idle_n[0], mw_idle_n[1], mw_idle_n[2], mw_idle_n[3], mw_idle_n[9], mw_idle_n[10], mw_idle_n[11]);
	}
	return now > ms ? now - ms : 1;
}
'''), ('''	api_scan_asked = true;
''', '''	api_scan_asked = true;
	mw_kick();                                  /* lavender: mk_modemirq.py */
'''), ('''	s_join_asked = true;
''', '''	s_join_asked = true;
	mw_kick();                                  /* lavender: mk_modemirq.py */
'''), ('''	IOSimpleLockUnlock(etxq_lock);
	if (!ok) {
		tx_drop++;
	}
''', '''	IOSimpleLockUnlock(etxq_lock);
	if (!ok) {
		tx_drop++;
	}
	mw_kick();                                  /* lavender: mk_modemirq.py */
'''), ('''	raw_id = id;
	raw_kind = kind;
''', '''	raw_id = id;
	raw_kind = kind;
	mw_kick();                                  /* lavender: mk_modemirq.py */
'''), ('''		if (glink && (ms == 3000 || ms == 20000)) {
			glink_summary();                /* early, before the iOS UI covers the console */
		}
''', '''		if (glink && ms >= (said == 0 ? 3000u : 20000u) && said < 2) {     /* lavender (mk_modemirq.py): ms may jump */
			said++;
			glink_summary();                /* early, before the iOS UI covers the console */
		}
'''), ('''	uint32_t idle_ms = 8, last_act = ~0u, quiet = 0, step = 1;
''', '''	uint32_t idle_ms = 8, last_act = ~0u, quiet = 0, step = 1, said = 0;
'''), ('''		step = (idle_ms > 1 && glink && ms >= 30000 && quiet >= 500) ? idle_ms : 1;
		lv_wlan_step = step;
		IOSleep(step);
''', '''		if (glink && ms >= 30000 && !mw_tried) {
			mw_start(ms);                   /* lavender: mk_modemirq.py */
		}
		if (mw_on) {
			step = mw_turn(ms, quiet, &lv_wlan_step);
			continue;
		}
		step = (idle_ms > 1 && glink && ms >= 30000 && quiet >= 500) ? idle_ms : 1;
		lv_wlan_step = step;
		IOSleep(step);
''')])
print('mk_modemirq: ok')
