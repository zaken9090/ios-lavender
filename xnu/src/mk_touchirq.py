"""lavender: touch wakes on the event line's interrupt instead of polling every 12 ms (patch 1262).

The touch thread looked at the TLMM latch of the event line (GPIO 67) every 12 ms with no finger down
(83 wake-ups a second for nothing, and a forced report read every 240 ms - software I2C, ~0.6 ms of
busy CPU each) and every 1 ms with a finger down. TLMM can raise its summary interrupt (SPI 208, INTID
240 on SDM660, the stock device tree's tlmm node) for a latched edge: the pin's INTR_ENABLE bit routes
the latch there. The GIC distributor gets that SPI as a level Group 1 interrupt to the boot CPU;
sleh_irq() calls the touch handler for it, which clears the latch, notes it and wakes the thread.
The thread then sleeps until the interrupt, or sweettouch_down_max (30) ms with a finger down (a lift
without an edge), or sweettouch_idle_ms (1000) ms without one (a safety read).

If the summary interrupt comes for other pins (no latch on ours) more than 2000 times in a second, the
SPI is switched off again and the thread polls as before. sweettouch_irq=0 polls as before; sweettouch_irq=N
uses INTID N (default 240).

usage: python mk_touchirq.py XNU_TREE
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


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


# --- the GIC distributor: one SPI on or off (pexpert/arm/pe_fiq.c) ---
load('pexpert/arm/pe_fiq.c')
sub('''#define gicr_read64(offset) (_gic_read64(gicr_pe_base + (offset)))
''', '''#define gicr_read64(offset) (_gic_read64(gicr_pe_base + (offset)))

#if defined(SWEET)
/*
 * lavender (xnu/src/mk_touchirq.py): a level-triggered SPI as Group 1 NS, routed to the CPU with
 * affinity `mpidr` (MPIDR_EL1 bits), on or off. Returns false before the GIC is mapped.
 */
bool lv_gic_spi(uint32_t intid, uint64_t mpidr, bool on);
bool
lv_gic_spi(uint32_t intid, uint64_t mpidr, bool on)
{
	uint32_t word = intid / 32, bit = 1u << (intid % 32);

	if (gicd_base == 0 || intid < 32 || intid >= 1020) {
		return false;
	}
	if (!on) {
		gicd_write32(0x180 + 4 * word, bit);                    /* GICD_ICENABLER */
		return true;
	}
	gicd_write32(0x80 + 4 * word, gicd_read32(0x80 + 4 * word) | bit);     /* GICD_IGROUPR: Group 1 */
	volatile uint8_t *prio = (volatile uint8_t *)(gicd_base + 0x400 + intid);
	*prio = 0xA0;                                                   /* GICD_IPRIORITYR, as the PPIs */
	uint32_t cfg = 0xC00 + 4 * (intid / 16);
	gicd_write32(cfg, gicd_read32(cfg) & ~(2u << (2 * (intid % 16))));      /* GICD_ICFGR: level */
	gicd_write32(0x6000 + 8 * intid, (uint32_t)(mpidr & 0xFFFFFF)); /* GICD_IROUTER: Aff2.Aff1.Aff0 */
	gicd_write32(0x6000 + 8 * intid + 4, (uint32_t)((mpidr >> 32) & 0xFF));
	gicd_write32(0x100 + 4 * word, bit);                            /* GICD_ISENABLER */
	return true;
}
#endif /* SWEET */
''')
save()

# --- sleh_irq(): one registered SPI handler ---
load('osfmk/arm64/sleh.c')
sub('''extern uint32_t lv_stall_on;            /* lavender (mk_stall.py): bsd/dev/sweet_usb.c */
''', '''extern uint32_t lv_stall_on;            /* lavender (mk_stall.py): bsd/dev/sweet_usb.c */
/* lavender (mk_touchirq.py): one SPI handled in the kernel itself (the touch event line) */
uint32_t lv_spi_intid;
void (*lv_spi_fn)(void);
''')
sub('''	} else {
		sleh_interrupt_handler_prologue(state, DBG_INTR_TYPE_OTHER);
		if (cdp->interrupt_handler) {''', '''	} else if (intid == lv_spi_intid && lv_spi_fn != NULL) {
		sleh_interrupt_handler_prologue(state, DBG_INTR_TYPE_OTHER);
		lv_spi_fn();
		__builtin_arm_wsr64("ICC_EOIR1_EL1", iar);
	} else {
		sleh_interrupt_handler_prologue(state, DBG_INTR_TYPE_OTHER);
		if (cdp->interrupt_handler) {''')
save()

# --- the touch thread ---
load('bsd/dev/sweet_touch.c')
sub('''static void
touch_sleep_ms(unsigned ms)
{
	static int chan;
	uint64_t deadline;
	clock_interval_to_deadline(ms, NSEC_PER_MSEC, &deadline);
	(void)assert_wait_deadline(&chan, THREAD_UNINT, deadline);
	thread_block(THREAD_CONTINUE_NULL);
}
''', '''/* lavender (mk_touchirq.py): the event line's interrupt wakes the thread on this channel */
static int lv_touch_chan;
static volatile uint32_t lv_touch_pending;      /* the handler cleared a latch the thread has not seen */
static volatile uint32_t lv_touch_irqs, lv_touch_foreign;
static uint32_t lv_touch_intid;
extern uint32_t lv_spi_intid;
extern void (*lv_spi_fn)(void);
extern bool lv_gic_spi(uint32_t intid, uint64_t mpidr, bool on);

static void
touch_sleep_ms(unsigned ms)
{
	uint64_t deadline;
	clock_interval_to_deadline(ms, NSEC_PER_MSEC, &deadline);
	(void)assert_wait_deadline(&lv_touch_chan, THREAD_UNINT, deadline);
	if (lv_touch_pending) {
		clear_wait(current_thread(), THREAD_AWAKENED);  /* (it came between the look and the wait) */
	} else {
		thread_block(THREAD_CONTINUE_NULL);
	}
}
''')
sub('''	if (edge) {
		pin_wr(lt.irq, 8, (3u << 5) | (1u << 4) | (1u << 2) | (1u << 1));     /* KPSS, raw status, rising edge */
		pin_wr(lt.irq, 0xc, 0);
		printf("SWEET TOUCH: reports on the event line's rising edge (intr cfg 0x%x)\\n", pin_rd(lt.irq, 8));
	}
	for (;;) {
		bool due;
		if (edge) {
			bool latched = (pin_rd(lt.irq, 0xc) & 1) != 0;
			if (latched) {
				pin_wr(lt.irq, 0xc, 0);         /* (before the read: an edge during it is kept) */
				if (++edges == 1) {
					printf("SWEET TOUCH: first edge latched\\n");
				}
			}
			if (any_down) {''', '''	/* lavender: the latch raises TLMM's summary interrupt, which wakes this thread (xnu/src/mk_touchirq.py) */
	uint32_t irq_id = 240, idle_ms = 1000;
	PE_parse_boot_argn("sweettouch_irq", &irq_id, sizeof(irq_id));
	PE_parse_boot_argn("sweettouch_idle_ms", &idle_ms, sizeof(idle_ms));
	if (idle_ms < 12) {
		idle_ms = 12;
	}
	if (!edge) {
		irq_id = 0;
	}
	if (edge) {
		pin_wr(lt.irq, 8, (3u << 5) | (1u << 4) | (1u << 2) | (1u << 1));     /* KPSS, raw status, rising edge */
		pin_wr(lt.irq, 0xc, 0);
		printf("SWEET TOUCH: reports on the event line's rising edge (intr cfg 0x%x)\\n", pin_rd(lt.irq, 8));
	}
	if (irq_id != 0) {
		const ml_topology_info_t *topo = ml_get_topology_info();
		uint64_t mpidr = topo != NULL && topo->boot_cpu != NULL ? topo->boot_cpu->phys_id : 0;
		lv_touch_intid = irq_id;
		lv_spi_fn = touch_irq;
		lv_spi_intid = irq_id;
		__builtin_arm_dmb(0xb);                 /* (DMB ISH: the handler is seen before the SPI is on) */
		if (lv_gic_spi(irq_id, mpidr, true)) {
			pin_wr(lt.irq, 8, pin_rd(lt.irq, 8) | 1u);              /* INTR_ENABLE: the latch goes to the summary */
			printf("SWEET TOUCH: event line on interrupt %u to CPU 0x%llx (intr cfg 0x%x)\\n", irq_id,
			    mpidr, pin_rd(lt.irq, 8));
		} else {
			lv_spi_intid = 0;
			irq_id = 0;
			printf("SWEET TOUCH: no GIC for interrupt %u, polling\\n", lv_touch_intid);
		}
	}
	for (;;) {
		bool due;
		if (irq_id != 0 && lv_touch_intid == 0) {
			irq_id = 0;                             /* the handler gave the interrupt up: poll */
			printf("SWEET TOUCH: interrupt off (%u for other pins), polling\\n", lv_touch_foreign);
		}
		if (edge) {
			bool latched = false;
			if (irq_id != 0) {
				/* (only the handler clears the latch: else it may find none and count a foreign one) */
				latched = lv_touch_pending != 0;
				lv_touch_pending = 0;
			} else if ((pin_rd(lt.irq, 0xc) & 1) != 0) {
				latched = true;
				pin_wr(lt.irq, 0xc, 0);         /* (before the read: an edge during it is kept) */
			}
			if (latched && ++edges == 1) {
				printf("SWEET TOUCH: first edge latched (%u interrupts)\\n", lv_touch_irqs);
			}
			if (irq_id != 0) {
				/* woken by the interrupt, or the wait ran out: a lift without an edge / a safety read */
				due = true;
			} else if (any_down) {''')
sub('''		touch_sleep_ms(any_down ? (edge ? down_ms : 8) : 12);
	}
}
''', '''		if (irq_id != 0) {
			touch_sleep_ms(any_down ? down_max : idle_ms);
		} else {
			touch_sleep_ms(any_down ? (edge ? down_ms : 8) : 12);
		}
	}
}
''')
# the handler, ahead of the thread
sub('''static void
touch_thread(void *arg __unused, wait_result_t wr __unused)
{''', '''/*
 * lavender (mk_touchirq.py): TLMM summary interrupt, interrupts off. Our latch: clear it, tell the
 * thread. Without it the summary is for another pin; past 2000 of those in a second the SPI goes off.
 */
static void
touch_irq(void)
{
	static uint64_t window;
	static uint32_t in_window;

	lv_touch_irqs++;
	if (pin_rd(lt.irq, 0xc) & 1) {
		pin_wr(lt.irq, 0xc, 0);
		lv_touch_pending = 1;
		thread_wakeup(&lv_touch_chan);
		return;
	}
	lv_touch_foreign++;
	uint64_t now = mach_absolute_time(), ns;
	absolutetime_to_nanoseconds(now - window, &ns);
	if (ns > NSEC_PER_SEC) {
		window = now;
		in_window = 0;
	}
	if (++in_window > 2000) {
		pin_wr(lt.irq, 8, pin_rd(lt.irq, 8) & ~1u);
		(void)lv_gic_spi(lv_touch_intid, 0, false);
		lv_spi_intid = 0;
		lv_touch_intid = 0;
		thread_wakeup(&lv_touch_chan);
	}
}

static void
touch_thread(void *arg __unused, wait_result_t wr __unused)
{''')
save()
print('ok')
