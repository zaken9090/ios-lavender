"""lavender: the eMMC driver sleeps while a command runs, after a short spin; I/O stats (patch 1312).

The eMMC driver (patch 1002) polls the SDHCI host for the end of every command with delay(1),
holding the one driver lock. At boot all 8 cores sit at 90-100 % for ~10 s; PosterBoard's main
thread waited on sweet_ufs_lock behind launchd, fmfd and suggestd (lv:wait, run pb1), so the lock
screen's wallpaper came ~6-7 s after display on (wp1, bs2x, bs3x). The spinning threads also took
CPU from everyone else. With the old boot-arg ufswait=1 (sleep 100 us between polls) it came after
3-5 s (uw1x, uw2x, uw3x).

Now the driver spins lv_emmc_spin_us (40) first - short reads end there, without a sleep's
latency - and then sleeps lv_emmc_nap_us (100) between polls. Sleeping is the default.

boot-args: ufswait=0 spins the whole command (as before); lv_emmc_spin_us, lv_emmc_nap_us;
lv_emmc_log=1 prints "LVIO" once a second while there is I/O: commands, KB read and written,
ms the card was busy, ms threads waited for the driver lock.

usage: python mk_emmcwait.py XNU_TREE
"""
import sys

tree = sys.argv[1]
path = f'{tree}/bsd/dev/sweet_ufs.c'
s = open(path, newline='').read()


def rep(old, new):
    global s
    assert s.count(old) == 1, (old, s.count(old))
    s = s.replace(old, new)


rep('''static LCK_MTX_DECLARE(sweet_ufs_lock, &sweet_ufs_grp);
''', '''static LCK_MTX_DECLARE(sweet_ufs_lock, &sweet_ufs_grp);

/* lavender: lv_emmc_spin_us / lv_emmc_nap_us / lv_emmc_log (xnu/src/mk_emmcwait.py) */
static uint32_t lv_emmc_spin_us = 40, lv_emmc_nap_us = 100, lv_emmc_log;
static struct {
	uint64_t t0;                    /* start of this interval */
	uint32_t cmds;
	uint64_t rd, wr;                /* bytes */
	uint64_t busy, wait;            /* absolute time */
	struct {
		char name[17];
		uint32_t kb;
	} who[12];                      /* who asked for the I/O (the strategy caller), "other" past 12 */
	uint32_t other_kb;
} lv_io;

extern void proc_selfname(char *buf, int size);

/* under the driver lock: count count bytes for the calling process */
static void
lv_io_who(uint32_t count)
{
	if (!lv_emmc_log) {
		return;
	}
	char me[17];
	proc_selfname(me, sizeof(me));
	for (unsigned i = 0; i < 12; i++) {
		if (lv_io.who[i].name[0] == 0) {
			strlcpy(lv_io.who[i].name, me, sizeof(lv_io.who[i].name));
		}
		if (strcmp(lv_io.who[i].name, me) == 0) {
			lv_io.who[i].kb += count >> 10;
			return;
		}
	}
	lv_io.other_kb += count >> 10;
}

/* after a transfer, outside the driver lock: one line a second while there is I/O */
static void
lv_io_say(void)
{
	uint64_t now = mach_absolute_time(), ns = 0;
	absolutetime_to_nanoseconds(now - lv_io.t0, &ns);
	if (!lv_emmc_log || ns < NSEC_PER_SEC) {
		return;
	}
	lck_mtx_lock(&sweet_ufs_lock);
	now = mach_absolute_time();                     /* (t0 may have moved past the first read) */
	absolutetime_to_nanoseconds(now - lv_io.t0, &ns);
	if (now < lv_io.t0 || ns < NSEC_PER_SEC) {
		lck_mtx_unlock(&sweet_ufs_lock);         /* another thread just said it */
		return;
	}
	uint64_t busy = 0, wait = 0;
	absolutetime_to_nanoseconds(lv_io.busy, &busy);
	absolutetime_to_nanoseconds(lv_io.wait, &wait);
	uint32_t cmds = lv_io.cmds;
	uint64_t rd = lv_io.rd, wr = lv_io.wr;
	char top[160];
	top[0] = 0;
	for (unsigned k = 0; k < 4; k++) {                /* the 4 biggest */
		unsigned best = 12;
		for (unsigned i = 0; i < 12; i++) {
			if (lv_io.who[i].name[0] && lv_io.who[i].kb > 0 &&
			    (best == 12 || lv_io.who[i].kb > lv_io.who[best].kb)) {
				best = i;
			}
		}
		if (best == 12) {
			break;
		}
		char one[40];
		snprintf(one, sizeof(one), " %s %u", lv_io.who[best].name, lv_io.who[best].kb);
		strlcat(top, one, sizeof(top));
		lv_io.who[best].kb = 0;
	}
	bzero(&lv_io, sizeof(lv_io));
	lv_io.t0 = now;
	lck_mtx_unlock(&sweet_ufs_lock);
	printf("LVIO %llu ms: cmds %u | read %llu KB | write %llu KB | busy %llu ms | lock wait %llu ms | KB by%s\\n",
	    ns / NSEC_PER_MSEC, cmds, rd >> 10, wr >> 10, busy / NSEC_PER_MSEC, wait / NSEC_PER_MSEC, top);
}
''')

# sd_wait: spin first, then sleep
rep('''	bool sleepable = su.wait && su.ready && ml_get_interrupts_enabled() &&
	    !ml_at_interrupt_context() && get_preemption_level() == 0;
	for (;;) {''', '''	bool sleepable = su.wait && su.ready && ml_get_interrupts_enabled() &&
	    !ml_at_interrupt_context() && get_preemption_level() == 0;
	uint64_t spin_end = 0, nap = 0;
	if (sleepable) {
		/* lavender (mk_emmcwait.py): short commands end inside the spin */
		nanoseconds_to_absolutetime((uint64_t)lv_emmc_spin_us * NSEC_PER_USEC, &spin_end);
		spin_end += mach_absolute_time();
		nanoseconds_to_absolutetime((uint64_t)lv_emmc_nap_us * NSEC_PER_USEC, &nap);
	}
	for (;;) {''')
rep('''		if (sleepable) {
			uint64_t wake;
			nanoseconds_to_absolutetime(100 * NSEC_PER_USEC, &wake);
			if (assert_wait_deadline((event_t)&su.wait, THREAD_UNINT, now + wake) == THREAD_WAITING) {''',
    '''		if (sleepable && now >= spin_end) {
			if (assert_wait_deadline((event_t)&su.wait, THREAD_UNINT, now + nap) == THREAD_WAITING) {''')

# mmc_rw: count
rep('''	if (nsect == 0 || nsect * MMC_SECTOR > BOUNCE_SIZE || sector + nsect > su.sectors) {
		return EINVAL;
	}
	for (uint32_t done = 0; done < nsect;) {''', '''	if (nsect == 0 || nsect * MMC_SECTOR > BOUNCE_SIZE || sector + nsect > su.sectors) {
		return EINVAL;
	}
	uint64_t lv_t = mach_absolute_time();       /* lavender: mk_emmcwait.py */
	if (write) {
		lv_io.wr += (uint64_t)nsect * MMC_SECTOR;
	} else {
		lv_io.rd += (uint64_t)nsect * MMC_SECTOR;
	}
	for (uint32_t done = 0; done < nsect;) {''')
rep('''		if (error) {
			return error;
		}
		done += n;
	}
	return 0;
}''', '''		lv_io.cmds++;
		if (error) {
			lv_io.busy += mach_absolute_time() - lv_t;
			return error;
		}
		done += n;
	}
	lv_io.busy += mach_absolute_time() - lv_t;
	return 0;
}''')

# strategy: lock wait, and the line
rep('''	lck_mtx_lock(&sweet_ufs_lock);
	for (uint32_t done = 0; done < count;) {''', '''	uint64_t lv_w = mach_absolute_time();
	lck_mtx_lock(&sweet_ufs_lock);
	lv_io.wait += mach_absolute_time() - lv_w;   /* lavender: mk_emmcwait.py */
	lv_io_who(count);
	for (uint32_t done = 0; done < count;) {''')
rep('''	lck_mtx_unlock(&sweet_ufs_lock);
	buf_unmap(bp);
''', '''	lck_mtx_unlock(&sweet_ufs_lock);
	buf_unmap(bp);
	lv_io_say();                                /* lavender: mk_emmcwait.py */
''')

# boot-args: sleeping by default
rep('''	su.wait = (wait == 1);''', '''	wait = 1;                       /* lavender (mk_emmcwait.py): sleep while a command runs; ufswait=0 spins */
	PE_parse_boot_argn("ufswait", &wait, sizeof(wait));
	PE_parse_boot_argn("lv_emmc_spin_us", &lv_emmc_spin_us, sizeof(lv_emmc_spin_us));
	PE_parse_boot_argn("lv_emmc_nap_us", &lv_emmc_nap_us, sizeof(lv_emmc_nap_us));
	PE_parse_boot_argn("lv_emmc_log", &lv_emmc_log, sizeof(lv_emmc_log));
	if (lv_emmc_nap_us < 10) {
		lv_emmc_nap_us = 10;
	}
	lv_io.t0 = mach_absolute_time();
	su.wait = (wait == 1);''')

open(path, 'w', newline='\n').write(s)
print('ok')
