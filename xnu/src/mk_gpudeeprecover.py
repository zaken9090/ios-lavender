"""lavender: when the soft GPU reset fails, power the GX domain down and bring the GPU up again (patch 1186).

The rare GPU hangs (CP at the WFI after Mesa's UCHE invalidate, IB1 rem 231) are usually cured by the
soft recovery (VBIF halt, RBBM_SW_RESET, cp_start), but in hs2 (and pg3's 21) it failed: "ring stuck:
rptr 0 wptr 9", RBBM_STATUS c00001c1 - the GPU stayed busy and the screen froze for good. Linux's
adreno_recover() power-cycles the GPU instead. Now, after the two soft tries:
  - ready = false and lv_gpu_down = 1 (the clock governor skips its steps; the metrics read nothing),
  - GX GDSC collapsed (SW_COLLAPSE), then GX clamped (msm gdsc_disable order), CX left on,
  - lavender_gpu_bringup(): the boot sequence again (GX BCR + AON reset, GDSC on, unclamp, clocks,
    rail votes, zap shader, SMMU), then cp_start().
lv_gpu_deep_recover=0: off. And the watchdog (1184) tries again, every 10 s up to 3 times, when a
recovery failed (gpuHung left the GPU "reported").

usage: python mk_gpudeeprecover.py XNU_TREE   (after mk_gpuwatchdog.py)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new):
    s = open(path, newline='').read()
    assert s.count(old) == 1, (path, old[:70], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


rpm = f'{tree}/iokit/Kernel/arm/TopazRpm.cpp'
patch(rpm, '''/* ---- for the RedwoodGPU driver (TopazAdreno.cpp, patch 1014) ---- */
extern "C" bool
lavender_gpu_bringup(void)
{''', '''/* lavender (mk_gpudeeprecover.py): the GX domain down for a recovery; lavender_gpu_bringup() brings it up */
extern "C" volatile uint32_t lv_gpu_down;
volatile uint32_t lv_gpu_down;

extern "C" void
lavender_gpu_power_off(void)
{
	uint32_t before = lv_r(lv_gpucc, 0x1094);

	lv_w(lv_gpucc, 0x1094, before | 1u);                    /* GX GDSC: SW_COLLAPSE */
	for (int i = 0; i < 1000 && (lv_r(lv_gpucc, 0x1094) & 0x80000000u); i++) {
		IODelay(10);
	}
	IODelay(1);
	lv_w(lv_gpucc, 0x130, lv_r(lv_gpucc, 0x130) | 1u);      /* then clamp, as msm gdsc_disable */
	LOG("LVGPU power off: gx %#x -> %#x clamp %#x", before, lv_r(lv_gpucc, 0x1094), lv_r(lv_gpucc, 0x130));
}

/* ---- for the RedwoodGPU driver (TopazAdreno.cpp, patch 1014) ---- */
extern "C" bool
lavender_gpu_bringup(void)
{''')
patch(rpm, '''	for (;;) {
		IOSleep(period);
		if (lv_gpu_safe && lv_gpu_pll_ok && lv_gpu_hi_mhz > 588) {''', '''	for (;;) {
		IOSleep(period);
		if (lv_gpu_down) {
			high = false;                   /* mk_gpudeeprecover.py: the GPU is being power-cycled */
			continue;
		}
		if (lv_gpu_safe && lv_gpu_pll_ok && lv_gpu_hi_mhz > 588) {''')
adr = f'{tree}/iokit/Kernel/arm/TopazAdreno.cpp'
patch(adr, '''extern "C" volatile uint32_t lv_gpu_gated, lv_gpu_safe;      /* TopazRpm.cpp (mk_gpusafe.py) */
''', '''extern "C" volatile uint32_t lv_gpu_gated, lv_gpu_safe;      /* TopazRpm.cpp (mk_gpusafe.py) */
extern "C" volatile uint32_t lv_gpu_down;                     /* TopazRpm.cpp (mk_gpudeeprecover.py) */
extern "C" void lavender_gpu_power_off(void);
extern "C" bool lavender_gpu_bringup(void);
''')
patch(adr, '''	} while (!ok && ++tries < 2);
''', '''	} while (!ok && ++tries < 2);
	{
		/* lavender (mk_gpudeeprecover.py): the soft reset did not do: power-cycle GX and start again */
		static int deep = -1;
		if (deep < 0) {
			uint32_t v = 1;
			PE_parse_boot_argn("lv_gpu_deep_recover", &v, sizeof(v));
			deep = v != 0;
		}
		static int deep_test = -1;      /* lv_gpu_deep_test=1: straight to the power cycle (to test it) */
		if (deep_test < 0) {
			uint32_t v = 0;
			PE_parse_boot_argn("lv_gpu_deep_test", &v, sizeof(v));
			deep_test = v != 0;
		}
		if (deep_test) {
			ok = false;
		}
		if (!ok && deep) {
			IOLog("TopazGPU: soft recovery failed (RBBM_STATUS %08x): power-cycling the GPU\\n", gpu_rd(0x4f5));
			ready = false;
			lv_gpu_down = 1;
			lavender_gpu_power_off();
			IODelay(1000);
			bool up = lavender_gpu_bringup();
			lv_gpu_down = 0;
			ok = up && cp_start();
			ready = true;
			tries++;
			IOLog("TopazGPU: power cycle %s (bring-up %s)\\n", ok ? "done" : "FAILED", up ? "ok" : "FAILED");
		}
	}
''')
rg = f'{tree}/iokit/Kernel/arm/RedwoodGPU.cpp'
patch(rg, '''	IOLockLock(gGPULock);
	uint64_t now = mach_absolute_time(), ns = 0;
	if (watched != 0 && !redwood_gpu_done(watched)) {''', '''	IOLockLock(gGPULock);
	uint64_t now = mach_absolute_time(), ns = 0;
	{
		/* lavender (mk_gpudeeprecover.py): a recovery that failed is tried again, every 10 s, 3 times */
		static uint64_t tried_at;
		static unsigned retries;
		uint64_t since_try = 0;
		absolutetime_to_nanoseconds(now - tried_at, &since_try);
		if (gGPUReported && retries < 3 && (tried_at == 0 || since_try >= 10 * NSEC_PER_SEC)) {
			retries++;
			tried_at = now;
			gGPUReported = false;
			IOLog("RedwoodGPU: recovery failed before: trying again (%u)\\n", retries);
			gpuHung("retry");
		}
	}
	if (watched != 0 && !redwood_gpu_done(watched)) {''')
print('ok')
