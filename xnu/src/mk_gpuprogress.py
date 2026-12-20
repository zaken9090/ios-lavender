"""lavender: a GPU that gets on with its queue is not reset (patch 1558).

The watchdog and gpuWait() timed one submission from when it became the newest, or was waited for. Portrait's neural network queues
thirty submissions of a tenth of a second each: the newest one took over two seconds, and a working GPU was reset. The time
counts from the last submission the GPU finished now.

usage: python mk_gpuprogress.py XNU_TREE   (after mk_gpuwatchdog.py)
"""
import sys

tree = sys.argv[1] + '/iokit/Kernel/arm/'


def patch(name, old, new):
    s = open(tree + name, newline='').read()
    assert s.count(old) == 1, (name, old[:70], s.count(old))
    open(tree + name, 'w', newline='\n').write(s.replace(old, new))


patch('TopazAdreno.cpp', '''uint32_t
redwood_gpu_last(void)
{''', '''/* the last submission the GPU is done with (mk_gpuprogress.py) */
uint32_t
redwood_gpu_reached(void)
{
	if (mem.va == NULL) {
		return 0;
	}
	sweet_dcache_flush((vm_offset_t)mem.va, 64);
	return *(volatile uint32_t *)mem.va;
}

uint32_t
redwood_gpu_last(void)
{''')
for f in ('TopazAdreno.cpp', 'RedwoodGPU.cpp'):
    patch(f, '''uint32_t redwood_gpu_last(void);
''', '''uint32_t redwood_gpu_last(void);
uint32_t redwood_gpu_reached(void);
''')
patch('RedwoodGPU.cpp', '''	static uint32_t watched;
	static uint64_t since;
''', '''	static uint32_t watched, reached;
	static uint64_t since;
''')
patch('RedwoodGPU.cpp', '''	uint64_t now = mach_absolute_time(), ns = 0;
	if (watched''', '''	uint64_t now = mach_absolute_time(), ns = 0;
	if (reached != redwood_gpu_reached()) {
		reached = redwood_gpu_reached();
		since = now;            /* (it gets on: a long queue is no hang) */
	}
	if (watched''')
patch('RedwoodGPU.cpp', '''	nanoseconds_to_absolutetime(milliseconds * NSEC_PER_MSEC, &patience);
	for (bool waited = false;; waited = true) {
''', '''	uint32_t reached = redwood_gpu_reached();
	uint64_t moved = began;
	nanoseconds_to_absolutetime(milliseconds * NSEC_PER_MSEC, &patience);
	for (bool waited = false;; waited = true) {
		if (milliseconds >= 1000 && reached != redwood_gpu_reached()) {
			reached = redwood_gpu_reached();
			moved = mach_absolute_time();   /* (the patience is for a GPU that stands still) */
		}
''')
patch('RedwoodGPU.cpp', '''		if (mach_absolute_time() - began >= patience || gGPUReported) {
			break; ''', '''		if (mach_absolute_time() - moved >= patience || gGPUReported) {
			break; ''')
