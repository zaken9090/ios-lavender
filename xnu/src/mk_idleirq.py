"""lavender: the audio (ADSP) thread and the USB thread wait for their interrupts in idle (patch 1341).

After mk_modemirq.py the kernel's own threads still used 2.8 % of a core with the screen off (run kt1,
sweetsample=kernel_task): topaz_audio_thread 0.9, lv_metrics_thread 0.7, ud_thread 0.7, lv_mix 0.5.

topaz_audio_thread: the ADSP sends the light / proximity reports all the time (~30 GLINK messages a second),
so "nothing for a second" never came and the thread looked at the FIFO every 2 ms. Now SPI 157
(glink-smem-native-xprt-adsp, edge) wakes it, and the idle wait (lv_audio_idle_ms) starts right after the
FIFO is empty. lv_audio_irq=0: as before.

ud_thread (the USB link of lv: commands and the log): it read the controller's event count every 1 ms. Now
the DWC3 interrupt (SPI 131, level: masked in the handler, on again after the events were taken) wakes it,
lv_usb_irq_ms (5: what the log loses before a reset) at most between two rounds. Events found 50 times with no interrupt, or 2000 interrupts
with no event: back to the 1 ms poll. lv_usb_irq=0: as before.

usage: python mk_idleirq.py XNU_TREE   (after mk_modemirq.py)
"""
import sys

tree = sys.argv[1]


def patch(path, subs):
    s = open(path, newline='').read()
    for old, new in subs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


patch(f'{tree}/iokit/Kernel/arm/TopazAudio.cpp', [('''static int aud_wake;
#define AUD_KICK() thread_wakeup((event_t)&aud_wake)
''', '''static int aud_wake;
/* mk_idleirq.py: the ADSP's GLINK interrupt wakes the thread too; the flag is for a wake-up just before the wait */
extern "C" bool lv_spin_set(uint32_t intid, void (*fn)(uint32_t), bool edge);  /* osfmk/arm64/sleh.c */
#define AUD_GLINK_INTID     (32 + 157)          /* glink-smem-native-xprt-adsp */
static volatile UInt32 aud_pending;
static bool aud_irq_on;
static uint32_t aud_irqs, aud_waits, aud_win_ms, aud_win_irqs;
#define AUD_KICK() (aud_pending = 1, thread_wakeup((event_t)&aud_wake))

/* interrupts off */
static void
aud_irq(uint32_t intid __unused)
{
	aud_irqs++;
	aud_pending = 1;
	thread_wakeup_prim((event_t)&aud_wake, FALSE, THREAD_AWAKENED);
}
'''), ('''	glink_register(ACHAN, apr_rx);                  /* lavender: APR (mk_audio4.py) */
	for (;;) {
		bool busy = glink_poll();
''', '''	glink_register(ACHAN, apr_rx);                  /* lavender: APR (mk_audio4.py) */
	{
		uint32_t want = 1;                      /* lavender: mk_idleirq.py */
		(void)PE_parse_boot_argn("lv_audio_irq", &want, sizeof(want));
		aud_irq_on = want != 0 && lv_spin_set(AUD_GLINK_INTID, aud_irq, true);
		LOG("t=%u.%03u SPI 157 (ADSP GLINK) %s (lv_audio_irq %u)", T, aud_irq_on ? "wakes the thread" : "not used: the thread polls",
		    want);
	}
	for (;;) {
		aud_pending = 0;                        /* (before the FIFO is read: what comes later ends the next wait) */
		bool busy = glink_poll();
'''), ('''			glink_summary();
		}
		static uint32_t idle_ms = ~0u, busy_at;
''', '''			glink_summary();
			if (aud_irq_on) {
				LOG("t=%u.%03u irq: %u interrupts, %u idle waits", T, aud_irqs, aud_waits);
			}
		}
		if (aud_irq_on && ms() - aud_win_ms >= 1000) {          /* lavender: mk_idleirq.py */
			if (aud_irqs - aud_win_irqs > 4000) {
				(void)lv_spin_set(AUD_GLINK_INTID, NULL, true);
				aud_irq_on = false;
				LOG("t=%u.%03u irq: %u interrupts in a second, the line is off: the thread polls", T, aud_irqs - aud_win_irqs);
			}
			aud_win_ms = ms();
			aud_win_irqs = aud_irqs;
		}
		static uint32_t idle_ms = ~0u, busy_at;
'''), ('''		    !a4_playing && ms() - busy_at >= 1000) {
			/* mk_audioidle.py: nothing to stream or record - wait for iOS (AUD_KICK) or the next poll */
			assert_wait_timeout((event_t)&aud_wake, THREAD_UNINT, idle_ms, 1000 * NSEC_PER_USEC);
			thread_block(THREAD_CONTINUE_NULL);
''', '''		    !a4_playing && (aud_irq_on || ms() - busy_at >= 1000)) {
			/* mk_audioidle.py: nothing to stream or record - wait for iOS (AUD_KICK) or the next poll;
			 * mk_idleirq.py: or for the ADSP's interrupt, and then at once after the FIFO is empty */
			assert_wait_timeout((event_t)&aud_wake, THREAD_UNINT, idle_ms, 1000 * NSEC_PER_USEC);
			if (aud_pending != 0) {
				(void)clear_wait(current_thread(), THREAD_AWAKENED);
			} else {
				aud_waits++;
				thread_block(THREAD_CONTINUE_NULL);
			}
''')])

patch(f'{tree}/bsd/dev/sweet_usb.c', [('''static void
ud_sleep_ms(unsigned ms)
{
''', '''/* lavender (mk_idleirq.py): the controller's interrupt instead of a look every millisecond.
 * ud_irq_mode: 0 poll, 1 interrupt, 2 wanted, not on yet */
extern bool lv_spin_set(uint32_t intid, void (*fn)(uint32_t), bool edge);       /* osfmk/arm64/sleh.c */
extern bool lv_spin_on(uint32_t intid);
extern bool lv_gic_spi(uint32_t intid, uint64_t mpidr, bool on);                /* pexpert/arm/pe_fiq.c */
#define UD_INTID        (32 + 131)              /* dwc3@a800000 */
static volatile uint32_t ud_irq_pending, ud_irq_masked;
static uint32_t ud_irq_mode = 2, ud_irq_ms = 5, ud_irqs, ud_irq_miss, ud_irq_empty, ud_irq_tries;

/* interrupts off. The line is up until the thread has written GEVNTCOUNT: masked here, on again there */
static void
ud_irq(uint32_t intid)
{
	(void)lv_gic_spi(intid, 0, false);
	ud_irq_masked = 1;
	ud_irqs++;
	ud_irq_pending = 1;
	thread_wakeup_prim((event_t)&ud_irq_mode, FALSE, THREAD_AWAKENED);
}

static void ud_irq_start(void);
static void ud_irq_after(uint32_t count, bool by_irq);

static void
ud_irq_wait(void)
{
	uint64_t deadline;
	clock_interval_to_deadline(ud_irq_ms, NSEC_PER_MSEC, &deadline);
	(void)assert_wait_deadline((event_t)&ud_irq_mode, THREAD_UNINT, deadline);
	if (ud_irq_pending != 0) {
		(void)clear_wait(current_thread(), THREAD_AWAKENED);
	} else {
		thread_block(THREAD_CONTINUE_NULL);
	}
}

static void
ud_sleep_ms(unsigned ms)
{
'''), ('''ud_thread(void *arg __unused, wait_result_t wr __unused)
{
	for (;;) {
		ud_beat = mach_absolute_time();         /* lavender (mk_rebootguard.py) */
		ud_cmd_now[0] = 0;
		ud_where = 1;
		uint32_t count = dwc_rd(GEVNTCOUNT) & 0xffff;
''', '''ud_thread(void *arg __unused, wait_result_t wr __unused)
{
	for (;;) {
		ud_beat = mach_absolute_time();         /* lavender (mk_rebootguard.py) */
		ud_cmd_now[0] = 0;
		ud_where = 1;
		bool by_irq = ud_irq_pending != 0;      /* lavender (mk_idleirq.py) */
		ud_irq_pending = 0;
		if (ud_irq_mode == 2 && (ud_irq_tries++ % 2000) == 0) {
			ud_irq_start();
		}
		uint32_t count = dwc_rd(GEVNTCOUNT) & 0xffff;
'''), ('''			dwc_wr(GEVNTCOUNT, count);
		}
		ud_where = 2;
		ud_tx_log();
		ud_where = 3;
		ud_sleep_ms(1);
	}
}
''', '''			dwc_wr(GEVNTCOUNT, count);
		}
		ud_irq_after(count, by_irq);
		ud_where = 2;
		ud_tx_log();
		ud_where = 3;
		if (ud_irq_mode == 1) {
			ud_irq_wait();
		} else {
			ud_sleep_ms(1);
		}
	}
}

static void
ud_irq_stop(const char *why)
{
	dwc_wr(GEVNTSIZ, (1u << 31) | UD_EVT_SIZE);
	(void)lv_spin_set(UD_INTID, NULL, false);
	ud_irq_mode = 0;
	printf("LV USB: irq: %s (%u interrupts so far): the thread looks every ms again\\n", why, ud_irqs);
}

static void
ud_irq_start(void)
{
	uint32_t want = 1;

	(void)PE_parse_boot_argn("lv_usb_irq", &want, sizeof(want));
	(void)PE_parse_boot_argn("lv_usb_irq_ms", &ud_irq_ms, sizeof(ud_irq_ms));
	ud_irq_ms = ud_irq_ms < 2 ? 2 : ud_irq_ms > 200 ? 200 : ud_irq_ms;
	if (want == 0) {
		ud_irq_mode = 0;
		printf("LV USB: irq: off (lv_usb_irq=0)\\n");
		return;
	}
	if (!lv_spin_set(UD_INTID, ud_irq, false)) {
		if (ud_irq_tries > 20000) {
			ud_irq_mode = 0;
			printf("LV USB: irq: no GIC line: the thread looks every ms\\n");
		}
		return;                                 /* (too early: once more 2000 rounds later) */
	}
	ud_irq_mode = 1;
	dwc_wr(GEVNTSIZ, UD_EVT_SIZE);                  /* the event interrupt unmasked */
	printf("LV USB: irq: SPI 131 wakes the thread, %u ms at most between two rounds (lv_usb_irq, lv_usb_irq_ms)\\n", ud_irq_ms);
}

/* after the events of one round were taken */
static void
ud_irq_after(uint32_t count, bool by_irq)
{
	if (ud_irq_mode != 1) {
		return;
	}
	if (ud_irq_masked) {
		ud_irq_masked = 0;
		(void)lv_spin_on(UD_INTID);
	}
	if (by_irq) {
		ud_irq_miss = 0;
		ud_irq_empty = count == 0 ? ud_irq_empty + 1 : 0;
	} else if (count != 0) {
		ud_irq_miss++;
	}
	if (ud_irq_miss >= 50) {
		ud_irq_stop("events without an interrupt 50 times");
	} else if (ud_irq_empty >= 2000) {
		ud_irq_stop("2000 interrupts without an event");
	}
}
''')])
print('mk_idleirq: ok')
