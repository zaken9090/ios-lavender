"""lavender: a USB restart command can no longer hang the phone's USB side (patch 1330).

"lv:fastboot" and "lv:reset" run in the USB thread: file systems out, the card's write cache out, the restart
reason into the PMIC, PS_HOLD low (patch 1283). On 2026-12-09 (boot vf1, 17 minutes up, screen off) the phone
took "lv:fastboot" and neither restarted nor answered again: no log, no command - the USB thread sat in one of
those steps, and only the keys could bring fastboot back.

Now the command first arms a timer of lv_reboot_guard seconds (10; 0 = off). If the command has not restarted
the phone by then, a thread call writes which step it was in (and the kernel log's tail, as the stall watchdog
does) to the pstore RAM and restarts into fastboot over the SPMI path that takes no lock. The next boot prints
it: "LVSTALL: it was a hung USB command or thread: lv:fastboot hung at: ...". For that the watchdog's SPMI channel
and PS_HOLD mapping are now prepared at every boot, not only with lv_stall on.

The same day's log does not say whether the thread hung in the command or just before it, so the thread
itself is watched too when asked (test boots): with lv_usb_guard=N a thread call looks every 5 s; a USB thread
that has not gone round its loop for N seconds gets the same treatment - its place in the loop (events / log
/ sleep), the command it is in and the log tail to pstore, restart into fastboot.

boot-args: lv_reboot_guard=N (seconds, default 10; 0 = no guard), lv_usb_guard=N (seconds, default 0 = off).

usage: python mk_rebootguard.py XNU_TREE   (after mk_venusdef.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_usb.c'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


# 1. the step the command is in, and the timer
sub('''/* lavender (mk_cleanreboot.py): the file systems and the card cache out before a USB-commanded reset */
static void
ud_reboot_sync(const char *why)
{''', '''/*
 * lavender (mk_rebootguard.py): a restart command that does not restart. ud_rb_stage: 0 none, 1 taken,
 * 2 file systems, 3 card cache, 4 restart reason / PS_HOLD. The guard itself is below the stall watchdog.
 */
static volatile uint32_t ud_rb_stage;
static const char *ud_rb_cmd;
static thread_call_t ud_rb_call;
static void ud_rb_guard(thread_call_param_t p0, thread_call_param_t p1);
static volatile uint64_t ud_beat;               /* lv_usb_guard: the USB thread's last round */
static volatile uint32_t ud_where;              /* 1 events, 2 log, 3 sleep */
static char ud_cmd_now[64];                     /* the command it is in */
static void ud_guard_start(void);

static void
ud_rb_arm(const char *cmd)
{
	uint32_t secs = 10;
	uint64_t deadline;

	(void)PE_parse_boot_argn("lv_reboot_guard", &secs, sizeof(secs));
	if (secs == 0) {
		return;
	}
	if (ud_rb_call == NULL) {
		ud_rb_call = thread_call_allocate(ud_rb_guard, NULL);
	}
	if (ud_rb_call == NULL) {
		return;
	}
	ud_rb_cmd = cmd;
	ud_rb_stage = 1;
	clock_interval_to_deadline(secs, NSEC_PER_SEC, &deadline);
	thread_call_enter_delayed(ud_rb_call, deadline);
}

/* lavender (mk_cleanreboot.py): the file systems and the card cache out before a USB-commanded reset */
static void
ud_reboot_sync(const char *why)
{''')
sub('''	uint64_t t0 = mach_absolute_time(), t1, t2, ns1, ns2;
	(void)sync_internal();
	t1 = mach_absolute_time();
	int f = sweet_ufs_flush();
''', '''	uint64_t t0 = mach_absolute_time(), t1, t2, ns1, ns2;
	if (ud_rb_stage != 0) {
		ud_rb_stage = 2;
	}
	(void)sync_internal();
	t1 = mach_absolute_time();
	if (ud_rb_stage != 0) {
		ud_rb_stage = 3;
	}
	int f = sweet_ufs_flush();
''')

# 2. the two commands arm it
sub('''		printf("LV USB: reset requested by the host\\n");
		ud_reboot_sync("lv:reset");
		ud_system_reset();''', '''		printf("LV USB: reset requested by the host\\n");
		ud_rb_arm("lv:reset");
		ud_reboot_sync("lv:reset");
		if (ud_rb_stage != 0) {
			ud_rb_stage = 4;
		}
		ud_system_reset();''')
sub('''	} else if (strcmp(cmd, "lv:fastboot") == 0) {
		ud_reboot_sync("lv:fastboot");
		ud_reboot_bootloader();''', '''	} else if (strcmp(cmd, "lv:fastboot") == 0) {
		ud_rb_arm("lv:fastboot");
		ud_reboot_sync("lv:fastboot");
		if (ud_rb_stage != 0) {
			ud_rb_stage = 4;
		}
		ud_reboot_bootloader();''')

# 2b. the USB thread says where it is
sub('''	for (;;) {
		uint32_t count = dwc_rd(GEVNTCOUNT) & 0xffff;
		if (count) {
			ud_sync(UD_EVT, UD_EVT_SIZE);''', '''	for (;;) {
		ud_beat = mach_absolute_time();         /* lavender (mk_rebootguard.py) */
		ud_cmd_now[0] = 0;
		ud_where = 1;
		uint32_t count = dwc_rd(GEVNTCOUNT) & 0xffff;
		if (count) {
			ud_sync(UD_EVT, UD_EVT_SIZE);''')
sub('''		ud_tx_log();
		ud_sleep_ms(1);
	}
}''', '''		ud_where = 2;
		ud_tx_log();
		ud_where = 3;
		ud_sleep_ms(1);
	}
}''')
sub('''	cmd[len] = 0;
	ud_rx_arm();''', '''	cmd[len] = 0;
	strlcpy(ud_cmd_now, cmd, sizeof(ud_cmd_now));   /* lavender (mk_rebootguard.py) */
	ud_rx_arm();''')
sub('''	lv_stall_prepare();     /* lavender (mk_stall.py) */''', '''	lv_stall_prepare();     /* lavender (mk_stall.py) */
	ud_guard_start();       /* lavender (mk_rebootguard.py) */''')

# 3. the watchdog's lock-free restart path is ready at every boot
sub('''	if (s == 0) {
		return;
	}
	lv_spmi_lock();
	lv_stall_ch = spmi_channel(PON_SOFT_RB_SPARE >> 8);''', '''	lv_spmi_lock();                         /* (mk_rebootguard.py: also with lv_stall off) */
	lv_stall_ch = spmi_channel(PON_SOFT_RB_SPARE >> 8);''')
sub('''	lv_stall_ps = ml_io_map(PS_HOLD_PA, 0x1000);
	nanoseconds_to_absolutetime((uint64_t)s * NSEC_PER_SEC, &lv_stall_thr);''', '''	lv_stall_ps = ml_io_map(PS_HOLD_PA, 0x1000);
	if (s == 0) {
		return;
	}
	nanoseconds_to_absolutetime((uint64_t)s * NSEC_PER_SEC, &lv_stall_thr);''')

# 4. the guard: the step and the log tail to pstore RAM, restart into fastboot without the SPMI lock
sub('''/* the last boot's dump, if any: printed and cleared */
static void''', '''/* lavender (mk_rebootguard.py): lv:fastboot / lv:reset did not restart the phone in time */
static void
ud_rb_guard(__unused thread_call_param_t p0, __unused thread_call_param_t p1)
{
	static const char *const steps[] = { "?", "its start", "the file system sync", "the card cache flush",
		                             "the restart itself (PMIC reason, PS_HOLD)" };
	struct lv_stall_hdr *h = &lv_stall_h;
	uint32_t st = ud_rb_stage, zero = 0;

	if (st == 0) {
		return;
	}
	if (st > 4) {
		st = 0;
	}
	printf("LV USB: %s did not restart the phone in time, stuck at %s: forced restart into fastboot\\n",
	    ud_rb_cmd ? ud_rb_cmd : "?", steps[st]);
	if (lv_stall_map == 0 ||
	    !__atomic_compare_exchange_n(&lv_stall_fired, &zero, 1, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
		return;
	}
	snprintf(h->panic, sizeof(h->panic), "%s hung at: %s", ud_rb_cmd ? ud_rb_cmd : "?", steps[st]);
	h->panicked = 2;
	h->panic_nbt = 0;
	(void)ml_set_interrupts_enabled(FALSE);
	lv_stall_fire(cpu_number(), 0);
}

/* lavender (mk_rebootguard.py): lv_usb_guard=N - the USB thread has not gone round for N seconds */
static uint32_t ud_guard_secs;
static thread_call_t ud_guard_call;

static void
ud_usb_guard(__unused thread_call_param_t p0, __unused thread_call_param_t p1)
{
	static const char *const places[] = { "?", "the events", "the log", "its sleep" };
	struct lv_stall_hdr *h = &lv_stall_h;
	uint64_t now = mach_absolute_time(), beat = ud_beat, ns = 0, deadline;
	uint32_t w = ud_where, zero = 0;
	char cmd[64];

	if (beat != 0 && now > beat) {
		absolutetime_to_nanoseconds(now - beat, &ns);
	}
	if (ns < (uint64_t)ud_guard_secs * NSEC_PER_SEC) {
		clock_interval_to_deadline(5, NSEC_PER_SEC, &deadline);
		thread_call_enter_delayed(ud_guard_call, deadline);
		return;
	}
	strlcpy(cmd, ud_cmd_now, sizeof(cmd));
	printf("LV USB: the USB thread is silent for %llu s (in %s, command \\"%s\\"): forced restart into fastboot\\n",
	    ns / NSEC_PER_SEC, places[w < 4 ? w : 0], cmd);
	if (lv_stall_map == 0 ||
	    !__atomic_compare_exchange_n(&lv_stall_fired, &zero, 1, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
		return;
	}
	snprintf(h->panic, sizeof(h->panic), "USB thread silent %llu s in %s, command \\"%s\\"", ns / NSEC_PER_SEC,
	    places[w < 4 ? w : 0], cmd);
	h->panicked = 2;
	h->panic_nbt = 0;
	(void)ml_set_interrupts_enabled(FALSE);
	lv_stall_fire(cpu_number(), 0);
}

static void
ud_guard_start(void)
{
	uint64_t deadline;

	(void)PE_parse_boot_argn("lv_usb_guard", &ud_guard_secs, sizeof(ud_guard_secs));
	if (ud_guard_secs == 0) {
		return;
	}
	ud_guard_call = thread_call_allocate(ud_usb_guard, NULL);
	if (ud_guard_call == NULL) {
		return;
	}
	clock_interval_to_deadline(5, NSEC_PER_SEC, &deadline);
	thread_call_enter_delayed(ud_guard_call, deadline);
	printf("LV USB: guard: a USB thread silent for %u s restarts the phone into fastboot (lv_usb_guard)\\n", ud_guard_secs);
}

/* the last boot's dump, if any: printed and cleared */
static void''')
sub('''		printf("LVSTALL: it was a PANIC (cpu%llu): %s\\n", h->fired_cpu, h->panic);''',
    '''		printf("LVSTALL: it was %s (cpu%llu): %s\\n", h->panicked == 2 ? "a hung USB command or thread" : "a PANIC",
		    h->fired_cpu, h->panic);''')

open(path, 'w', newline='\n').write(s)
print('mk_rebootguard: ok')
