"""lavender: the Venus interrupt wakes the message pump instead of a 1 ms poll (patch 1328).

The pump of the AppleD5500 emulation (patch 1325) looked at the message queue every 1 ms while a session
or a waiter lived - 1000 wake-ups a second for a paused video too - and every second otherwise. Venus has
an interrupt for "a message for the host" (and its watchdog): SPI 287 of the stock device tree's vidc node,
INTID 319, level. Now:
- osfmk/arm64/sleh.c has a second SPI handled in the kernel itself (the first is the touch line,
  patch 1262): lv_spi2_set(intid, fn) routes it to the boot CPU as a Group 1 level interrupt;
- the handler does what venus_isr() of Linux does, interrupts off: reads WRAPPER_INTR_STATUS, writes
  CPU_CS_A2HSOFTINTCLR and WRAPPER_INTR_CLEAR (the line is level: it must drop before the return), notes
  the status for the pump and wakes it;
- the pump sleeps until that interrupt, a waiter's wake-up, or lv_venus_irq_ms (default 100) with a
  session or waiter / 1000 ms without one - a safety look, no longer the clock of the decoder. The wait
  is taken before the look at the "interrupt came" flag, so a wake-up between the two is not lost.
Guards: more than 20000 interrupts in a second switch the SPI off again; 20 messages found with no
interrupt ever taken do the same ("no interrupt"); both fall back to the 1 ms poll and say so.
The session's last line now also tells the interrupts and the pump's wake-ups.

boot-args: lv_venus_irq=INTID (default 319; 0 = poll as before), lv_venus_irq_ms=MS (default 100).

usage: python mk_venusirq.py XNU_TREE
"""
import sys

tree = sys.argv[1]
s = ''


def load(rel):
    global s, path
    path = f'{tree}/{rel}'
    s = open(path, newline='').read()


def save():
    open(path, 'w', newline='\n').write(s)


def rep(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


# --- a second SPI handled in the kernel ---
load('osfmk/arm64/sleh.c')
rep('''uint32_t lv_spi_intid;
void (*lv_spi_fn)(void);
''', '''uint32_t lv_spi_intid;
void (*lv_spi_fn)(void);
/* lavender (mk_venusirq.py): a second one (the Venus interrupt), to the boot CPU; fn NULL = off */
uint32_t lv_spi2_intid;
void (*lv_spi2_fn)(void);
extern bool lv_gic_spi(uint32_t intid, uint64_t mpidr, bool on);
bool lv_spi2_set(uint32_t intid, void (*fn)(void));
bool
lv_spi2_set(uint32_t intid, void (*fn)(void))
{
	const ml_topology_info_t *topo = ml_get_topology_info();
	uint64_t mpidr = topo != NULL && topo->boot_cpu != NULL ? topo->boot_cpu->phys_id : 0;

	if (fn == NULL) {
		bool ok = lv_spi2_intid != 0 && lv_gic_spi(lv_spi2_intid, 0, false);
		lv_spi2_intid = 0;
		return ok;
	}
	lv_spi2_fn = fn;
	lv_spi2_intid = intid;
	__builtin_arm_dmb(0xb);                 /* (DMB ISH: the handler is seen before the SPI is on) */
	if (!lv_gic_spi(intid, mpidr, true)) {
		lv_spi2_intid = 0;
		return false;
	}
	return true;
}
''')
rep('''	} else if (intid == lv_spi_intid && lv_spi_fn != NULL) {
		sleh_interrupt_handler_prologue(state, DBG_INTR_TYPE_OTHER);
		lv_spi_fn();
		__builtin_arm_wsr64("ICC_EOIR1_EL1", iar);
''', '''	} else if (intid == lv_spi_intid && lv_spi_fn != NULL) {
		sleh_interrupt_handler_prologue(state, DBG_INTR_TYPE_OTHER);
		lv_spi_fn();
		__builtin_arm_wsr64("ICC_EOIR1_EL1", iar);
	} else if (intid == lv_spi2_intid && lv_spi2_fn != NULL) {
		sleh_interrupt_handler_prologue(state, DBG_INTR_TYPE_OTHER);
		lv_spi2_fn();                           /* lavender: mk_venusirq.py */
		__builtin_arm_wsr64("ICC_EOIR1_EL1", iar);
''')
save()

# --- Venus ---
load('iokit/Kernel/arm/LavenderVenus.cpp')
rep('''extern "C" void     sweet_dcache_flush(vm_offset_t addr, unsigned length);     /* osfmk/arm/caches.c: dc civac */
''', '''extern "C" void     sweet_dcache_flush(vm_offset_t addr, unsigned length);     /* osfmk/arm/caches.c: dc civac */
extern "C" bool     lv_spi2_set(uint32_t intid, void (*fn)(void));             /* osfmk/arm64/sleh.c (mk_venusirq.py) */
''')

# the status the handler cleared reaches drain(); messages are counted
rep('''static void
drain(void)
{
	uint32_t st = rd(vb, WRAPPER_INTR_STATUS);
	if (st != 0) {
		wr(vb, CPU_CS_A2HSOFTINTCLR, 1);
		wr(vb, WRAPPER_INTR_CLEAR, st);
''', '''/* lavender (mk_venusirq.py): the Venus interrupt */
static uint32_t s_irq_id;                       /* its INTID; 0: the pump polls */
static uint32_t s_irq_ms = 100;                 /* lv_venus_irq_ms: the pump's safety look with a session */
static volatile uint32_t s_irq_pending;         /* the handler ran, the pump has not drained since */
static volatile uint32_t s_irq_count, s_irq_status;
static volatile uint32_t s_irq_storm;           /* the handler switched the SPI off */
static uint32_t s_msgs, s_pump_wakes;

static void
drain(void)
{
	uint32_t st = rd(vb, WRAPPER_INTR_STATUS);
	if (s_irq_status != 0) {
		st |= s_irq_status;             /* what the handler read and cleared */
		s_irq_status = 0;
	}
	if (st != 0) {
		wr(vb, CPU_CS_A2HSOFTINTCLR, 1);
		wr(vb, WRAPPER_INTR_CLEAR, st);
''')
rep('''		uint32_t dw = q_read(1, pkt, sizeof(pkt) / 4);
		if (dw == 0) {
			break;
		}
''', '''		uint32_t dw = q_read(1, pkt, sizeof(pkt) / 4);
		if (dw == 0) {
			break;
		}
		s_msgs++;
''')

rep('''static void
d5_pump(void *arg __unused, wait_result_t wr_ __unused)
{
	IOLockLock(s_vlock);
	for (;;) {
		drain();
		uint64_t dl;
		clock_interval_to_deadline(s_live != 0 ? 1 : 1000, kMillisecondScale, &dl);
		(void)IOLockSleepDeadline(s_vlock, &s_pump_ev, dl, THREAD_UNINT);
	}
}
''', '''/*
 * lavender (mk_venusirq.py): the Venus interrupt, interrupts off - as venus_isr() of Linux: the status read
 * and cleared (a level line: it drops before the return), the pump woken.
 */
static void
venus_irq(void)
{
	static uint64_t window;
	static uint32_t in_window;
	uint32_t st = rd(vb, WRAPPER_INTR_STATUS);
	wr(vb, CPU_CS_A2HSOFTINTCLR, 1);
	wr(vb, WRAPPER_INTR_CLEAR, st);
	s_irq_status |= st;
	s_irq_count++;
	uint64_t now = mach_absolute_time(), ns = 0;
	absolutetime_to_nanoseconds(now - window, &ns);
	if (ns > 1000000000ull) {
		window = now;
		in_window = 0;
	}
	if (++in_window > 20000) {
		(void)lv_spi2_set(0, NULL);             /* a line that does not drop: back to the poll */
		s_irq_storm = 1;
	}
	s_irq_pending = 1;
	IOLockWakeup(s_vlock, &s_pump_ev, false);
}

static void
d5_pump(void *arg __unused, wait_result_t wr_ __unused)
{
	uint32_t msgs0 = 0;
	IOLockLock(s_vlock);
	if (s_irq_id != 0) {
		msgs0 = s_msgs;
		if (lv_spi2_set(s_irq_id, venus_irq)) {
			LOG("t=%u D5: messages on interrupt %u (a safety look every %u ms with a session)", ms(), s_irq_id, s_irq_ms);
		} else {
			LOG("D5: no GIC for interrupt %u: the pump polls", s_irq_id);
			s_irq_id = 0;
		}
	}
	for (;;) {
		s_irq_pending = 0;
		drain();
		s_pump_wakes++;
		if (s_irq_id != 0 && s_irq_storm != 0) {
			LOG("t=%u D5: interrupt %u switched off (more than 20000 in a second): the pump polls", ms(), s_irq_id);
			s_irq_id = 0;
		} else if (s_irq_id != 0 && s_irq_count == 0 && s_msgs - msgs0 >= 20) {
			LOG("t=%u D5: 20 messages and no interrupt %u: switched off, the pump polls", ms(), s_irq_id);
			(void)lv_spi2_set(0, NULL);
			s_irq_id = 0;
		}
		uint64_t dl;
		if (s_irq_id == 0) {
			clock_interval_to_deadline(s_live != 0 ? 1 : 1000, kMillisecondScale, &dl);
			(void)IOLockSleepDeadline(s_vlock, &s_pump_ev, dl, THREAD_UNINT);
			continue;
		}
		/* the wait first, then the flag: an interrupt between them ends the wait (the handler takes no lock) */
		clock_interval_to_deadline(s_live != 0 ? s_irq_ms : 1000, kMillisecondScale, &dl);
		(void)assert_wait_deadline((event_t)&s_pump_ev, THREAD_UNINT, dl);
		IOLockUnlock(s_vlock);
		if (s_irq_pending != 0) {
			(void)clear_wait(current_thread(), THREAD_AWAKENED);
		} else {
			(void)thread_block(THREAD_CONTINUE_NULL);
		}
		IOLockLock(s_vlock);
	}
}
''')

rep('''		LOG("t=%u D5 %s: session ended: %u frames, %u done, %u FBDs, %u errors, %u index mismatches, %u copied,"
		    " %u us per frame", ms(), s->who, s->frames, s->done, s->fbds, s->errs, s->mism, s->copies,
		    s->fbds != 0 ? (unsigned)(s->dec_us / s->fbds) : 0);
''', '''		LOG("t=%u D5 %s: session ended: %u frames, %u done, %u FBDs, %u errors, %u index mismatches, %u copied,"
		    " %u us per frame", ms(), s->who, s->frames, s->done, s->fbds, s->errs, s->mism, s->copies,
		    s->fbds != 0 ? (unsigned)(s->dec_us / s->fbds) : 0);
		LOG("D5: since boot %u messages, %u interrupts (%s), %u pump wake-ups", s_msgs, s_irq_count,
		    s_irq_id != 0 ? "on" : "off: polling", s_pump_wakes);     /* mk_venusirq.py */
''')

rep('''	PE_parse_boot_argn("lv_d5_log", &s_d5_log, sizeof(s_d5_log));
''', '''	PE_parse_boot_argn("lv_d5_log", &s_d5_log, sizeof(s_d5_log));
	s_irq_id = 319;                         /* lavender (mk_venusirq.py): SPI 287 of the vidc node */
	PE_parse_boot_argn("lv_venus_irq", &s_irq_id, sizeof(s_irq_id));
	PE_parse_boot_argn("lv_venus_irq_ms", &s_irq_ms, sizeof(s_irq_ms));
	if (s_irq_ms < 1) {
		s_irq_ms = 1;
	}
''')
save()
print('mk_venusirq: ok')
