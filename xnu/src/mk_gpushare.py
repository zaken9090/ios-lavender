"""lavender: the GPU's busy share in the LVM line against the cycles it had (patch 1501).

The LVM line divided the second's busy cycles by the clock at the moment of the sample: a second spent partly at 647 MHz
and sampled at 300 showed "86 % at 300 MHz" when the GPU was half idle (Time-lapse, run tp1217a). TopazRpm now adds up
the cycles the GPU had (the clock times the time at it) at every clock change; the share is busy cycles over those,
and the MHz shown is their mean over the second.

usage: python mk_gpushare.py XNU_TREE
"""
import sys

T = sys.argv[1] + '/iokit/Kernel/arm/'


def edit(f, pairs):
    s = open(T + f, newline='').read()
    for a, b in pairs:
        assert s.count(a) == 1, (f, s.count(a), a[:70])
        s = s.replace(a, b)
    open(T + f, 'w', newline='').write(s)


edit('TopazRpm.cpp', [
    ('''static void
lv_gpu_rcg(uint32_t src, uint32_t div, uint32_t mhz)
{
''', '''/* lavender (mk_gpushare.py): the GPU's cycles so far (the clock times the time at it), for LavenderMetrics */
static uint64_t lv_gpu_cyc, lv_gpu_cyc_t;
static void
lv_gpu_cyc_add(uint64_t now)
{
	uint64_t ns = 0;
	if (lv_gpu_cyc_t != 0 && now > lv_gpu_cyc_t) {
		absolutetime_to_nanoseconds(now - lv_gpu_cyc_t, &ns);
	}
	lv_gpu_cyc += ns * lv_gpu_now_mhz / 1000;
	lv_gpu_cyc_t = now;
}
extern "C" uint64_t lv_gpu_cycles(void);
uint64_t
lv_gpu_cycles(void)
{
	boolean_t on = ml_set_interrupts_enabled(FALSE);
	lv_gpu_cyc_add(mach_absolute_time());
	uint64_t c = lv_gpu_cyc;
	ml_set_interrupts_enabled(on);
	return c;
}

static void
lv_gpu_rcg(uint32_t src, uint32_t div, uint32_t mhz)
{
	{
		boolean_t on = ml_set_interrupts_enabled(FALSE);
		lv_gpu_cyc_add(mach_absolute_time());
		ml_set_interrupts_enabled(on);
	}
'''),
])
edit('LavenderMetrics.cpp', [
    ('''extern "C" volatile uint32_t lv_gpu_now_mhz;    /* TopazRpm.cpp: the gfx3d clock now (mk_gpupll.py) */
''', '''extern "C" volatile uint32_t lv_gpu_now_mhz;    /* TopazRpm.cpp: the gfx3d clock now (mk_gpupll.py) */
extern "C" uint64_t lv_gpu_cycles(void);        /* TopazRpm.cpp (mk_gpushare.py) */
'''),
    ('''			if (gpu_had && ns != 0 && busy >= gpu_before) {
				share = (busy - gpu_before) * 100000 / ((uint64_t)mhz * ns);    /* cycles / (MHz x ns / 1000) in percent */
			}
''', '''			static uint64_t cyc_before;             /* lavender (mk_gpushare.py) */
			const uint64_t cyc = lv_gpu_cycles();
			if (gpu_had && ns != 0 && busy >= gpu_before) {
				share = (busy - gpu_before) * 100000 / ((uint64_t)mhz * ns);    /* cycles / (MHz x ns / 1000) in percent */
				if (cyc > cyc_before && cyc_before != 0) {
					share = (busy - gpu_before) * 100 / (cyc - cyc_before);
					mhz = (uint32_t)((cyc - cyc_before) * 1000 / ns);       /* the second's mean clock */
				}
			}
			cyc_before = cyc;
'''),
])
print('mk_gpushare: ok')
