r"""lavender: cameras, step 1 - which sensors are in this phone (patch 1355, DIAG).

`lv:camid` powers the three camera modules for about two seconds, scans both CCI (camera I2C) buses and
prints every address that answers with the bytes at the usual chip-ID registers; then everything goes
back as it was. Nothing runs without the command.

What it does, after the stock device tree and Linux (clk/qcom/mmcc-sdm660.c, i2c-qcom-cci.c,
pinctrl-sdm660.c, pinctrl-spmi-gpio.c):
  clocks   GCC mmss_noc_cfg_ahb and the GPLL0/2 vote for MMSS; MMCC mnoc_ahb, camss_top GDSC, camss_top_ahb,
           camss_ahb, cci_ahb, cci 37.5 MHz (GPLL0/2 / 8), mclk0 / mclk1 / mclk3 from the 19.2 MHz crystal
           (24 MHz would need MMPLL10; a sensor answers its ID at 19.2 as well)
  rails    VIO = PM660 L11 through RPM (left on afterwards: others may use it), AVDD = TLMM 46 and 62,
           DVDD = PM660L GPIO 3 and 4 (only if they are LV/MV GPIOs; their registers are put back)
  pins     TLMM 36-39 CCI, 32 / 33 / 35 mclk, resets 48 / 52 / 47, standby 45, VAF 50; all put back
  CCI      reset, 100 kHz timing, one-byte write to each address 0x08-0x77 on both masters; for an address
           that answers: 16-bit register 0x0000 (2 bytes: Samsung), 0x0016 (2: Sony), 0x300a (3: OmniVision)
           and 8-bit register 0x02 (2: OV02A10)
Lines "LV CAM: ...".

usage: python mk_camid.py XNU_TREE   (after mk_logowake2.py)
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
    r'''	} else if (strncmp(cmd, "lv:snsfake ", 11) == 0) {''',
    r'''	} else if (strcmp(cmd, "lv:camid") == 0) {
		extern void lv_cam_id(void);            /* lavender (mk_camid.py): bsd/dev/sweet_cam.c */
		lv_cam_id();
	} else if (strncmp(cmd, "lv:snsfake ", 11) == 0) {''')])

patch(f'{tree}/bsd/conf/files', [(
    'bsd/dev/sweet_mux.c			standard\n',
    'bsd/dev/sweet_mux.c			standard\nbsd/dev/sweet_cam.c			standard\n')])

open(f'{tree}/bsd/dev/sweet_cam.c', 'w', newline='').write(r'''/*
 * lavender (xnu/src/mk_camid.py): DIAG lv:camid - power the camera modules, scan the two CCI buses, print
 * the chip IDs, put everything back. Register use after Linux: clk/qcom/mmcc-sdm660.c, i2c/busses/
 * i2c-qcom-cci.c ("qcom,msm8996-cci" timing, as sdm630.dtsi), pinctrl/qcom/pinctrl-sdm660.c,
 * pinctrl-spmi-gpio.c, and the stock device tree's camera nodes.
 */
#if defined(ARM64_BOARD_CONFIG_SWEET)
#include <sys/param.h>
#include <sys/systm.h>
#include <kern/thread.h>
#include <kern/clock.h>
#include <machine/machine_routines.h>
#include <pexpert/pexpert.h>
#include <libkern/OSAtomic.h>

extern void thread_set_thread_name(struct thread *th, const char *name);
extern int lv_pmic_byte(int write, unsigned addr, uint8_t *val);        /* bsd/dev/sweet_usb.c: slave << 16 | register */
extern bool topaz_rpm_write(uint32_t set, uint32_t type, uint32_t id, uint32_t key, uint32_t value);
extern void IOSleep(unsigned milliseconds);
extern vm_offset_t ml_io_map(vm_offset_t, vm_size_t);
void lv_cam_id(void);

#define GCC_PA          0x00100000u
#define MMCC_PA         0x0c8c0000u
#define CCI_PA          0x0ca0c000u
#define TLMM_SOUTH_PA   0x03100000u
#define TLMM_NORTH_PA   0x03900000u

/* MMCC */
#define MNOC_AHB        0x5024
#define CAMSS_GDSC      0x34a0
#define CAMSS_TOP_AHB   0x3484
#define CAMSS_AHB       0x348c
#define CCI_AHB         0x3348
#define CCI_CLK         0x3344
#define CCI_RCG         0x3300
/* CCI */
#define CCI_HW_VERSION  0x0
#define CCI_RESET_CMD   0x4
#define CCI_QUEUE_START 0x8
#define CCI_HALT_REQ    0x34
#define CCI_M(m, r)     (0x100u + 0x100u * (m) + (r))           /* SCL_CTL 0, SDA_CTL_0..2 4 8 0xc, MISC 0x10, READ_DATA 0x18, BUF_LEVEL 0x1c */
#define CCI_Q(m, q, r)  (0x300u + 0x200u * (m) + 0x100u * (q) + (r))    /* EXEC_WORD_CNT 0, CUR_WORD_CNT 4, LOAD_DATA 0x10 */
#define CCI_IRQ_GCLR    0xc00
#define CCI_IRQ_MASK    0xc04
#define CCI_IRQ_CLR     0xc08
#define CCI_IRQ_STATUS  0xc0c

static vm_offset_t cam_gcc_cfg, cam_gcc_vote, cam_mmcc, cam_cci;
static volatile uint32_t cam_busy;

static inline uint32_t
rd(vm_offset_t b, uint32_t off)
{
	uint32_t v = *(volatile uint32_t *)(b + off);
	__asm__ volatile ("dmb oshld" ::: "memory");
	return v;
}

static inline void
wr(vm_offset_t b, uint32_t off, uint32_t v)
{
	*(volatile uint32_t *)(b + off) = v;
	__asm__ volatile ("dsb sy" ::: "memory");
}

struct cam_pin {
	uint8_t  pin, north;
	uint32_t cfg;                   /* what the probe wants */
	uint8_t  high;                  /* for outputs: the level while powered */
	vm_offset_t va;
	uint32_t old_cfg, old_io;
};
/* CFG: pull [1:0] (3 up), function << 2, (mA / 2 - 1) << 6, output enable bit 9 */
static struct cam_pin cam_pins[] = {
	{ 36, 0, 0x007, 0 }, { 37, 0, 0x007, 0 }, { 38, 0, 0x007, 0 }, { 39, 0, 0x007, 0 },     /* CCI data / clock 0, 1 */
	{ 32, 0, 0x044, 0 }, { 33, 0, 0x044, 0 }, { 35, 0, 0x044, 0 },                          /* mclk0, mclk1, mclk3 */
	{ 46, 0, 0x200, 1 }, { 62, 1, 0x200, 1 },                                               /* AVDD 2.8 V: depth + front, main */
	{ 50, 0, 0x200, 1 },                                                                    /* main: VAF */
	{ 45, 0, 0x200, 1 },                                                                    /* front: standby (high = run) */
	{ 48, 0, 0x200, 1 }, { 52, 0, 0x200, 1 }, { 47, 0, 0x200, 1 },                          /* resets: depth, main, front */
};
#define CAM_NPINS       (sizeof(cam_pins) / sizeof(cam_pins[0]))
#define CAM_FIRST_OUT   7
#define CAM_FIRST_RESET 11

static bool
cam_branch(uint32_t off, bool on, const char *name)
{
	uint32_t v = rd(cam_mmcc, off);

	wr(cam_mmcc, off, on ? (v | 1) : (v & ~1u));
	if (!on) {
		return true;
	}
	for (int i = 0; i < 200; i++) {
		if (!(rd(cam_mmcc, off) & (1u << 31))) {
			return true;
		}
		delay(10);
	}
	printf("LV CAM: clock %s does not start (0x%08x)\n", name, rd(cam_mmcc, off));
	return false;
}

static bool
cam_rcg(uint32_t off, uint32_t cfg, const char *name)
{
	wr(cam_mmcc, off + 4, cfg);
	wr(cam_mmcc, off, rd(cam_mmcc, off) | 1);
	for (int i = 0; i < 500; i++) {
		if (!(rd(cam_mmcc, off) & 1)) {
			return true;
		}
		delay(10);
	}
	printf("LV CAM: clock source %s takes no update (cmd 0x%08x)\n", name, rd(cam_mmcc, off));
	return false;
}

static void
cci_timing(void)
{
	for (unsigned m = 0; m < 2; m++) {      /* 100 kHz at 37.5 MHz */
		wr(cam_cci, CCI_M(m, 0x00), 0x00c900ae);
		wr(cam_cci, CCI_M(m, 0x04), 0x00cc00e7);
		wr(cam_cci, CCI_M(m, 0x08), 0x001600a2);
		wr(cam_cci, CCI_M(m, 0x0c), 0xe3);
		wr(cam_cci, CCI_M(m, 0x10), 0x63);
	}
}

static bool
cci_reset(void)
{
	wr(cam_cci, CCI_IRQ_MASK, 0);                   /* polled */
	wr(cam_cci, CCI_RESET_CMD, 0x0f73f3f7);
	for (int i = 0; i < 200; i++) {
		uint32_t st = rd(cam_cci, CCI_IRQ_STATUS);
		if (st & (1u << 24)) {
			wr(cam_cci, CCI_IRQ_CLR, st);
			wr(cam_cci, CCI_IRQ_GCLR, 1);
			cci_timing();
			return true;
		}
		delay(500);
	}
	printf("LV CAM: CCI reset not acknowledged (status 0x%08x)\n", rd(cam_cci, CCI_IRQ_STATUS));
	return false;
}

/* 0 done, 1 no answer (NACK), 2 another error, 3 nothing in 100 ms */
static int
cci_run(unsigned m, unsigned q, uint32_t done)
{
	uint32_t err = m ? 0x60ee6000u : 0x18000ee6u, nack = 1u << (27 + 2 * m + q);

	wr(cam_cci, CCI_Q(m, q, 0x00), rd(cam_cci, CCI_Q(m, q, 0x04)));
	wr(cam_cci, CCI_QUEUE_START, 1u << (2 * m + q));
	for (int i = 0; i < 1000; i++) {
		uint32_t st = rd(cam_cci, CCI_IRQ_STATUS);
		if (st & (done | err)) {
			wr(cam_cci, CCI_IRQ_CLR, st);
			wr(cam_cci, CCI_IRQ_GCLR, 1);
			if (st & err) {
				(void)cci_reset();
				return (st & nack) ? 1 : 2;
			}
			return 0;
		}
		delay(100);
	}
	(void)cci_reset();
	return 3;
}

static int
cci_write(unsigned m, unsigned addr, const uint8_t *data, unsigned n)
{
	uint8_t b[12] = { (uint8_t)(9 | (n << 4)) };

	if (n > 10) {
		return 2;
	}
	memcpy(b + 1, data, n);
	wr(cam_cci, CCI_Q(m, 0, 0x10), 1 | (addr << 4));
	for (unsigned i = 0; i < n + 1; i += 4) {
		wr(cam_cci, CCI_Q(m, 0, 0x10), b[i] | (uint32_t)b[i + 1] << 8 | (uint32_t)b[i + 2] << 16 | (uint32_t)b[i + 3] << 24);
	}
	wr(cam_cci, CCI_Q(m, 0, 0x10), 0x108);          /* report, with its interrupt */
	return cci_run(m, 0, 1u << (4 + 12 * m));
}

static int
cci_read(unsigned m, unsigned addr, uint8_t *out, unsigned n)
{
	wr(cam_cci, CCI_Q(m, 1, 0x10), 1 | (addr << 4));
	wr(cam_cci, CCI_Q(m, 1, 0x10), 10 | (n << 4));
	int r = cci_run(m, 1, 1u << (12 * m));
	if (r != 0) {
		return r;
	}
	uint32_t words = rd(cam_cci, CCI_M(m, 0x1c));
	if (words != n / 4 + 1) {
		printf("LV CAM: CCI %u: %u words to read, %u expected\n", m, words, n / 4 + 1);
	}
	unsigned got = 0;
	for (uint32_t w = 0; w < words && w < 4; w++) {
		uint32_t v = rd(cam_cci, CCI_M(m, 0x18));
		for (unsigned k = 0; k < 4; k++) {
			if ((w != 0 || k != 0) && got < n) {    /* the first byte is not data */
				out[got++] = (uint8_t)(v >> (8 * k));
			}
		}
	}
	return got == n ? 0 : 2;
}

/* the bytes at a register; -1 when the chip does not answer that */
static int
cam_reg(unsigned m, unsigned addr, unsigned reg, unsigned width, unsigned n, uint32_t *val)
{
	uint8_t a[2] = { (uint8_t)(reg >> 8), (uint8_t)reg }, d[4] = { 0 };

	if (cci_write(m, addr, width == 2 ? a : a + 1, width) != 0 || cci_read(m, addr, d, n) != 0) {
		return -1;
	}
	*val = 0;
	for (unsigned i = 0; i < n; i++) {
		*val = *val << 8 | d[i];
	}
	return 0;
}

static void
cam_scan(unsigned m)
{
	unsigned found = 0;

	for (unsigned addr = 0x08; addr < 0x78; addr++) {
		uint8_t zero = 0;
		int r = cci_write(m, addr, &zero, 1);
		if (r == 1) {
			continue;
		}
		if (r != 0) {
			printf("LV CAM: bus %u address 0x%02x: error %d\n", m, addr, r);
			continue;
		}
		uint32_t s = 0, y = 0, o = 0, b = 0;
		int rs = cam_reg(m, addr, 0x0000, 2, 2, &s), ry = cam_reg(m, addr, 0x0016, 2, 2, &y);
		int ro = cam_reg(m, addr, 0x300a, 2, 3, &o), rb = cam_reg(m, addr, 0x02, 1, 2, &b);
		found++;
		printf("LV CAM: bus %u address 0x%02x answers: [0x0000] %04x%s [0x0016] %04x%s [0x300a] %06x%s [0x02] %04x%s\n", m, addr,
		    s, rs ? "?" : "", y, ry ? "?" : "", o, ro ? "?" : "", b, rb ? "?" : "");
	}
	printf("LV CAM: bus %u: %u addresses answer\n", m, found);
}

static void
cam_thread(void *arg __unused, wait_result_t w __unused)
{
	static const uint32_t mclk_rcg[3] = { 0x3360, 0x3390, 0x33f0 }, mclk_br[3] = { 0x3384, 0x33b4, 0x3414 };
	static const unsigned pm_gpio[2] = { 0x2c200, 0x2c300 };        /* PM660L GPIO 3, 4: DVDD */
	uint8_t pm_old[2][3], sub[2] = { 0, 0 };
	bool pm_ok[2] = { false, false };
	uint32_t old_vote, old_cfg_ahb, old_gdsc, old_mnoc;
	bool ok = true;

	if (cam_mmcc == 0) {
		cam_gcc_cfg = ml_io_map(GCC_PA + 0x9000, 0x1000);
		cam_gcc_vote = ml_io_map(GCC_PA + 0x52000, 0x1000);
		cam_mmcc = ml_io_map(MMCC_PA, 0xf000);
		cam_cci = ml_io_map(CCI_PA, 0x1000);
		for (unsigned i = 0; i < CAM_NPINS; i++) {
			cam_pins[i].va = ml_io_map((cam_pins[i].north ? TLMM_NORTH_PA : TLMM_SOUTH_PA) + 0x1000u * cam_pins[i].pin, 0x1000);
		}
	}
	if (cam_gcc_cfg == 0 || cam_gcc_vote == 0 || cam_mmcc == 0 || cam_cci == 0) {
		printf("LV CAM: map failed\n");
		cam_busy = 0;
		return;
	}
	old_cfg_ahb = rd(cam_gcc_cfg, 0x004);
	old_vote = rd(cam_gcc_vote, 0x00c);
	old_gdsc = rd(cam_mmcc, CAMSS_GDSC);
	old_mnoc = rd(cam_mmcc, MNOC_AHB);
	printf("LV CAM: before: GCC mmss cfg_ahb 0x%08x gpll0 vote 0x%08x; MMCC mnoc_ahb 0x%08x camss gdsc 0x%08x top_ahb 0x%08x cci 0x%08x\n",
	    old_cfg_ahb, old_vote, old_mnoc, old_gdsc, rd(cam_mmcc, CAMSS_TOP_AHB), rd(cam_mmcc, CCI_CLK));

	/* bus clocks, the power domain, the camera clocks */
	wr(cam_gcc_cfg, 0x004, old_cfg_ahb | 1);
	wr(cam_gcc_vote, 0x00c, old_vote | 1);          /* GPLL0 / 2 into MMSS */
	ok = cam_branch(MNOC_AHB, true, "mnoc_ahb");
	wr(cam_mmcc, CAMSS_GDSC, old_gdsc & ~1u);
	for (int i = 0; ok && i < 500 && !(rd(cam_mmcc, CAMSS_GDSC) & (1u << 31)); i++) {
		delay(100);
	}
	if (!(rd(cam_mmcc, CAMSS_GDSC) & (1u << 31))) {
		printf("LV CAM: the camera power domain does not come up (0x%08x)\n", rd(cam_mmcc, CAMSS_GDSC));
		ok = false;
	}
	ok = ok && cam_branch(CAMSS_TOP_AHB, true, "camss_top_ahb") && cam_branch(CAMSS_AHB, true, "camss_ahb") &&
	    cam_branch(CCI_AHB, true, "cci_ahb") && cam_rcg(CCI_RCG, 0x060f, "cci") && cam_branch(CCI_CLK, true, "cci");

	/* pins as they are now; resets low, the rails, the clocks, resets high */
	for (unsigned i = 0; i < CAM_NPINS; i++) {
		cam_pins[i].old_cfg = rd(cam_pins[i].va, 0);
		cam_pins[i].old_io = rd(cam_pins[i].va, 4);
	}
	for (unsigned i = 0; i < 2; i++) {
		pm_ok[i] = lv_pmic_byte(0, pm_gpio[i] + 0x05, &sub[i]) == 0 && (sub[i] == 0x10 || sub[i] == 0x11) &&
		    lv_pmic_byte(0, pm_gpio[i] + 0x40, &pm_old[i][0]) == 0 && lv_pmic_byte(0, pm_gpio[i] + 0x44, &pm_old[i][1]) == 0 &&
		    lv_pmic_byte(0, pm_gpio[i] + 0x46, &pm_old[i][2]) == 0;
		printf("LV CAM: PM660L GPIO %u: subtype 0x%02x, mode 0x%02x out 0x%02x enable 0x%02x%s\n", 3 + i, sub[i], pm_old[i][0],
		    pm_old[i][1], pm_old[i][2], pm_ok[i] ? "" : ": not touched");
	}
	if (ok) {
		for (unsigned i = CAM_FIRST_RESET; i < CAM_NPINS; i++) {
			wr(cam_pins[i].va, 4, 0);
			wr(cam_pins[i].va, 0, cam_pins[i].cfg);
		}
		IOSleep(2);
		for (unsigned i = CAM_FIRST_OUT; i < CAM_FIRST_RESET; i++) {    /* AVDD, VAF, standby */
			wr(cam_pins[i].va, 4, cam_pins[i].high ? 2 : 0);
			wr(cam_pins[i].va, 0, cam_pins[i].cfg);
		}
		IOSleep(2);
		for (unsigned i = 0; i < 2; i++) {                              /* DVDD */
			uint8_t mode = 0x01, out = 0x80, en = 0x80;
			if (pm_ok[i]) {
				(void)lv_pmic_byte(1, pm_gpio[i] + 0x44, &out);
				(void)lv_pmic_byte(1, pm_gpio[i] + 0x40, &mode);
				(void)lv_pmic_byte(1, pm_gpio[i] + 0x46, &en);
			}
		}
		IOSleep(2);
		bool vio = topaz_rpm_write(0, 0x616f646cu /* ldoa */, 11, 0x00007675u /* uv */, 1800000) &&
		    topaz_rpm_write(0, 0x616f646cu, 11, 0x6e657773u /* swen */, 1);
		printf("LV CAM: VIO (PM660 L11, 1.8 V) %s\n", vio ? "asked from RPM" : "RPM did not take it");
		IOSleep(5);
		for (unsigned i = 0; i < CAM_FIRST_OUT; i++) {                  /* CCI and mclk pins */
			wr(cam_pins[i].va, 0, cam_pins[i].cfg);
		}
		for (unsigned i = 0; i < 3; i++) {
			ok = cam_rcg(mclk_rcg[i], 0, "mclk") && cam_branch(mclk_br[i], true, "mclk") && ok;     /* the crystal, 19.2 MHz */
		}
		IOSleep(2);
		for (unsigned i = CAM_FIRST_RESET; i < CAM_NPINS; i++) {
			wr(cam_pins[i].va, 4, 2);
		}
		IOSleep(20);
	}
	if (ok && cci_reset()) {
		printf("LV CAM: CCI version 0x%08x; scanning\n", rd(cam_cci, CCI_HW_VERSION));
		cam_scan(0);
		cam_scan(1);
	}

	/* everything back */
	for (unsigned i = CAM_FIRST_RESET; i < CAM_NPINS; i++) {
		wr(cam_pins[i].va, 4, 0);
	}
	IOSleep(2);
	for (unsigned i = 0; i < 3; i++) {
		(void)cam_branch(mclk_br[i], false, "mclk");
	}
	for (unsigned i = 0; i < 2; i++) {
		if (pm_ok[i]) {
			(void)lv_pmic_byte(1, pm_gpio[i] + 0x46, &pm_old[i][2]);
			(void)lv_pmic_byte(1, pm_gpio[i] + 0x40, &pm_old[i][0]);
			(void)lv_pmic_byte(1, pm_gpio[i] + 0x44, &pm_old[i][1]);
		}
	}
	for (unsigned i = 0; i < CAM_NPINS; i++) {
		wr(cam_pins[i].va, 4, cam_pins[i].old_io & 2);
		wr(cam_pins[i].va, 0, cam_pins[i].old_cfg);
	}
	(void)cam_branch(CCI_CLK, false, "cci");
	(void)cam_branch(CCI_AHB, false, "cci_ahb");
	(void)cam_branch(CAMSS_AHB, false, "camss_ahb");
	(void)cam_branch(CAMSS_TOP_AHB, false, "camss_top_ahb");
	wr(cam_mmcc, CAMSS_GDSC, (rd(cam_mmcc, CAMSS_GDSC) & ~1u) | (old_gdsc & 1));
	wr(cam_mmcc, MNOC_AHB, (rd(cam_mmcc, MNOC_AHB) & ~1u) | (old_mnoc & 1));
	wr(cam_gcc_vote, 0x00c, (rd(cam_gcc_vote, 0x00c) & ~1u) | (old_vote & 1));
	wr(cam_gcc_cfg, 0x004, (rd(cam_gcc_cfg, 0x004) & ~1u) | (old_cfg_ahb & 1));
	printf("LV CAM: done, the modules are off again (VIO left on)\n");
	cam_busy = 0;
}

void
lv_cam_id(void)
{
	thread_t thread;

	if (!OSCompareAndSwap(0, 1, &cam_busy)) {
		printf("LV CAM: still running\n");
		return;
	}
	printf("LV USB: DIAG lv:camid: the camera modules are powered for a moment and asked who they are (mk_camid.py)\n");
	if (kernel_thread_start(cam_thread, NULL, &thread) == KERN_SUCCESS) {
		thread_set_thread_name(thread, "lv_cam");
		thread_deallocate(thread);
	} else {
		cam_busy = 0;
	}
}
#endif /* ARM64_BOARD_CONFIG_SWEET */
''')
print('mk_camid: ok')
