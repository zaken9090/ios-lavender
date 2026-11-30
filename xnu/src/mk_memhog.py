r"""lavender: lv_memhog=N - N kernel threads, each bound to a Silver core (CPUs 4..), copy 16 MB buffers without end
(diagnostic, patch 1218; default 0 = none). A memory load beside the UI that takes no Gold CPU: how much the
home screen's fps depends on memory (the GPU waits ~800 ns a request). Line every 10 s:
"LV MEMHOG: cpuN M MB/s copied". lv_memhog_delay=S: start S seconds after the metrics (default 0).

usage: python mk_memhog.py XNU_TREE   (TOPAZ_MIXED kernels: kernel threads may run on Silver)
"""
import sys

tree = sys.argv[1]


def patch(path, old, new, count=1):
    s = open(path, newline='').read()
    assert s.count(old) == count, (path, old[:80], s.count(old))
    s = s.replace(old, new)
    open(path, 'w', newline='\n').write(s)


M = f'{tree}/iokit/Kernel/arm/LavenderMetrics.cpp'
patch(M, r'''	if (kernel_thread_start(metrics_thread, NULL, &t) == KERN_SUCCESS) {
		thread_set_thread_name(t, "lv_metrics_thread");
		thread_deallocate(t);
	}
}''', r'''	if (kernel_thread_start(metrics_thread, NULL, &t) == KERN_SUCCESS) {
		thread_set_thread_name(t, "lv_metrics_thread");
		thread_deallocate(t);
	}
	/* lavender (mk_memhog.py): lv_memhog=N memory-load threads on Silver */
	uint32_t hog = 0;
	(void)PE_parse_boot_argn("lv_memhog", &hog, sizeof(hog));
	for (uint32_t i = 0; i < hog && i < 4; i++) {
		thread_t h;
		if (kernel_thread_start_priority(lv_memhog_thread, (void *)(uintptr_t)(4 + i), 4, &h) == KERN_SUCCESS) {
			thread_set_thread_name(h, "lv_memhog");
			thread_deallocate(h);
		}
	}
}''')
patch(M, r'''processor_t cpu_to_processor(int cpu);''', r'''processor_t cpu_to_processor(int cpu);
extern "C" processor_t thread_bind(processor_t processor);
extern "C" kern_return_t kernel_thread_start_priority(thread_continue_t, void *, integer_t, thread_t *);

/* lavender (mk_memhog.py): copy 16 MB buffers on one Silver core, forever */
static void
lv_memhog_thread(void *arg, __unused wait_result_t w)
{
	int cpu = (int)(uintptr_t)arg;
	uint32_t delay_s = 0;
	(void)PE_parse_boot_argn("lv_memhog_delay", &delay_s, sizeof(delay_s));
	if (delay_s != 0) {
		IOSleep(delay_s * 1000);
	}
	processor_t p = cpu_to_processor(cpu);
	if (p == PROCESSOR_NULL) {
		IOLog("LV MEMHOG: no cpu%d\n", cpu);
		return;
	}
	(void)thread_bind(p);
	IOSleep(1);
	const size_t sz = 16u << 20;
	uint8_t *a = (uint8_t *)IOMallocAligned(sz, 4096), *b = (uint8_t *)IOMallocAligned(sz, 4096);
	if (a == NULL || b == NULL) {
		IOLog("LV MEMHOG: no memory on cpu%d\n", cpu);
		return;
	}
	memset(a, 0x5a, sz);
	uint64_t t0 = mach_absolute_time(), copied = 0;
	for (;;) {
		memcpy(b, a, sz);
		memcpy(a, b, sz);
		copied += 2 * sz;
		uint64_t now = mach_absolute_time(), ns;
		absolutetime_to_nanoseconds(now - t0, &ns);
		if (ns >= 10ull * NSEC_PER_SEC) {
			IOLog("LV MEMHOG: cpu%d %llu MB/s copied\n", cpu, (copied >> 20) * 1000000000ull / ns);
			copied = 0;
			t0 = now;
		}
	}
}''')
print('ok')
