r"""lavender: the flashlight LEDs, step 1 - DIAG lv:torch (patch 1376).

`lv:torch MA [MS]` lights the two rear LEDs (PM660L flash module, slave 3 at 0xd300) in torch mode with MA
milliamperes each for MS milliseconds (default 1500, at most 5000), then puts the module back as it was.
`lv:torch 0` switches it off at once. MA is capped at 100 (the stock device tree's torch current; its
clamp register holds 200). Nothing runs without the command.

The module reads type 0x18, subtype 0x03 - the three-channel layout of PMI8998 in Linux's
drivers/leds/flash/leds-qcom-flash.c (mvflash_3ch_pmi8998_regs), which this follows for torch mode:
  0x40+ch  safety timer (0: none, torch)          0x43+ch  target current, (MA / 5 mA) - 1
  0x46     bit 7 module enable                    0x47     current resolution, 2 bits a channel (3: 5 mA)
  0x49+ch  strobe: software, active high (0x01)   0x4c     channel enable bits
  0x08-0x0a  status (faults), printed while lit
Channels 0 and 1 (the stock "flashlight" = torch_0 + torch_1; channel 2 is not used here). Every write goes
through lv_pmic_byte (the kernel's SPMI lock). Lines "LV TORCH: ...".

usage: python mk_torch.py XNU_TREE   (after mk_swipeshot.py)
"""
import sys

tree = sys.argv[1]


def patch(path, pairs):
    s = open(path, newline='').read()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:70], s.count(old))
        s = s.replace(old, new)
    open(path, 'w', newline='').write(s)


patch(f'{tree}/bsd/dev/sweet_usb.c', [(
    r'''	} else if (strcmp(cmd, "lv:camid") == 0) {''',
    r'''	} else if (strncmp(cmd, "lv:torch ", 9) == 0) {
		extern void lv_torch_cmd(const char *arg);      /* lavender (mk_torch.py): bsd/dev/sweet_torch.c */
		lv_torch_cmd(cmd + 9);
	} else if (strcmp(cmd, "lv:camid") == 0) {''')])

patch(f'{tree}/bsd/conf/files', [(
    'bsd/dev/sweet_cam.c			standard\n',
    'bsd/dev/sweet_cam.c			standard\nbsd/dev/sweet_torch.c			standard\n')])

open(f'{tree}/bsd/dev/sweet_torch.c', 'w', newline='').write(r'''/*
 * lavender (xnu/src/mk_torch.py): DIAG lv:torch MA [MS] - the rear LEDs in torch mode for a moment.
 * Registers after Linux's drivers/leds/flash/leds-qcom-flash.c (PMI8998 three-channel layout).
 */
#if defined(ARM64_BOARD_CONFIG_SWEET)
#include <sys/param.h>
#include <sys/systm.h>
#include <kern/thread.h>
#include <kern/clock.h>
#include <libkern/OSAtomic.h>

extern int lv_pmic_byte(int write, unsigned addr, uint8_t *val);        /* bsd/dev/sweet_usb.c: slave << 16 | register */

#define TORCH_BASE      0x3d300u
#define TORCH_MAX_MA    100u
#define TORCH_MAX_MS    5000u

static volatile UInt32 torch_busy;
static volatile uint32_t torch_stop;
static uint32_t torch_ma, torch_ms;

static int
treg(int write, unsigned reg, uint8_t *v)
{
	return lv_pmic_byte(write, TORCH_BASE + reg, v);
}

extern void IOSleep(unsigned milliseconds);
void lv_torch_cmd(const char *arg);

static void
torch_sleep_ms(uint32_t ms)
{
	for (uint32_t t = 0; t < ms && !torch_stop; t += 50) {          /* (lv:torch 0 ends it within 50 ms) */
		IOSleep(ms - t < 50 ? ms - t : 50);
	}
}

static void
torch_thread(void *arg, wait_result_t wr)
{
	(void)arg;
	(void)wr;
	uint8_t type = 0, sub = 0, old[0x0d], v, st[3] = { 0, 0, 0 };
	int bad = 0;

	if (treg(0, 0x04, &type) != 0 || treg(0, 0x05, &sub) != 0 || type != 0x18 || sub != 0x03) {
		printf("LV TORCH: not the module expected (type %#x subtype %#x): nothing done\n", type, sub);
		torch_busy = 0;
		return;
	}
	for (unsigned i = 0; i < sizeof(old); i++) {
		bad |= treg(0, 0x40 + i, &old[i]);
	}
	if (bad) {
		printf("LV TORCH: registers not read: nothing done\n");
		torch_busy = 0;
		return;
	}
	printf("LV TORCH: before: timer %02x %02x itarget %02x %02x module %02x ires %02x strobe %02x %02x enable %02x\n",
	    old[0], old[1], old[3], old[4], old[6], old[7], old[9], old[10], old[12]);
	/* off first, as Linux's brightness_set does */
	v = old[12] & ~3u;
	bad |= treg(1, 0x4c, &v);
	for (unsigned ch = 0; ch < 2; ch++) {
		v = 0;                                          /* no safety timer: torch */
		bad |= treg(1, 0x40 + ch, &v);
		v = (uint8_t)(torch_ma / 5 - 1);                /* 5 mA steps */
		bad |= treg(1, 0x43 + ch, &v);
		v = 0x01;                                       /* software strobe, level, active high */
		bad |= treg(1, 0x49 + ch, &v);
	}
	v = (uint8_t)((old[7] & ~0x0fu) | 0x0f);                /* channels 0 and 1: 5 mA resolution */
	bad |= treg(1, 0x47, &v);
	v = (uint8_t)(old[6] | 0x80);
	bad |= treg(1, 0x46, &v);
	if (!bad) {
		v = (uint8_t)(old[12] | 3);
		bad |= treg(1, 0x4c, &v);
	}
	printf("LV TORCH: on, %u mA a LED for %u ms (writes %s)\n", torch_ma, torch_ms, bad ? "FAILED" : "ok");
	for (uint32_t t = 0; !bad && t < torch_ms && !torch_stop; t += 250) {
		torch_sleep_ms(torch_ms - t < 250 ? torch_ms - t : 250);
		if (t % 1000 == 0) {
			(void)treg(0, 0x08, &st[0]);
			(void)treg(0, 0x09, &st[1]);
			(void)treg(0, 0x0a, &st[2]);
			printf("LV TORCH: +%u ms status %02x %02x %02x\n", t + 250, st[0], st[1], st[2]);
		}
	}
	/* off and everything back */
	v = old[12];
	v &= ~3u;
	(void)treg(1, 0x4c, &v);
	v = old[6];
	(void)treg(1, 0x46, &v);
	(void)treg(1, 0x47, &old[7]);
	for (unsigned ch = 0; ch < 2; ch++) {
		(void)treg(1, 0x40 + ch, &old[ch]);
		(void)treg(1, 0x43 + ch, &old[3 + ch]);
		(void)treg(1, 0x49 + ch, &old[9 + ch]);
	}
	printf("LV TORCH: off, registers put back\n");
	torch_busy = 0;
}

void
lv_torch_cmd(const char *arg)
{
	uint32_t n[2] = { 0, 1500 };
	int k = 0;
	thread_t thread;

	for (const char *p = arg; *p != 0 && k < 2; k++) {
		while (*p == ' ') {
			p++;
		}
		if (*p < '0' || *p > '9') {
			break;
		}
		n[k] = 0;
		while (*p >= '0' && *p <= '9') {
			n[k] = n[k] * 10 + (uint32_t)(*p++ - '0');
		}
	}
	if (n[0] == 0) {
		torch_stop = 1;
		printf("LV TORCH: off asked\n");
		return;
	}
	if (!OSCompareAndSwap(0, 1, &torch_busy)) {
		printf("LV TORCH: already lit\n");
		return;
	}
	torch_ma = n[0] < 5 ? 5 : n[0] > TORCH_MAX_MA ? TORCH_MAX_MA : n[0];
	torch_ms = n[1] > TORCH_MAX_MS ? TORCH_MAX_MS : n[1];
	torch_stop = 0;
	printf("LV USB: DIAG lv:torch %u mA %u ms (mk_torch.py)\n", torch_ma, torch_ms);
	if (kernel_thread_start(torch_thread, NULL, &thread) == KERN_SUCCESS) {
		thread_set_thread_name(thread, "lv_torch");
		thread_deallocate(thread);
	} else {
		torch_busy = 0;
	}
}
#endif /* ARM64_BOARD_CONFIG_SWEET */
''')
print('mk_torch: ok')
