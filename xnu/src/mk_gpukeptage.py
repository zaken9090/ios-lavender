"""lavender: kept GPU buffers go after 60 s also in a program that makes no more (patch 1505).

A GPU buffer a program gives back is kept for its next one of the same size (RedwoodGPU keep()), for at most
GPU_KEPT_SECONDS - but that age was checked only when the program made a new buffer. A program that stops drawing kept
them for good: mediaserverd held 16 of them, 88 MB, 90 s after the camera was closed (run vm1217e). A thread call now
looks every 10 s and lets go of those kept for longer than 60 s, in every client. lv_gpu_keptage=0: as before.

usage: python mk_gpukeptage.py XNU_TREE
"""
import sys

p = sys.argv[1] + '/iokit/Kernel/arm/RedwoodGPU.cpp'
s = open(p, newline='').read()


def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:70])
    s = s.replace(a, b)


sub('''	friend void lv_gpu_bufs_one(RedwoodGPUUserClient *uc, task_t t, const char *name);
''', '''	friend void lv_gpu_bufs_one(RedwoodGPUUserClient *uc, task_t t, const char *name);
	friend void lv_gpu_kept_age(thread_call_param_t, thread_call_param_t);
''')
sub('''extern "C" void lv_gpu_bufs(task_t t, const char *name);
''', '''/* lavender (mk_gpukeptage.py): every 10 s, kept buffers older than GPU_KEPT_SECONDS go, in every client */
static thread_call_t lv_gpu_age_call;
void lv_gpu_kept_age(thread_call_param_t, thread_call_param_t);
void
lv_gpu_kept_age(thread_call_param_t, thread_call_param_t)
{
	uint64_t old, now = mach_absolute_time(), deadline;
	uint32_t n = 0;
	uint64_t bytes = 0;
	nanoseconds_to_absolutetime(GPU_KEPT_SECONDS * NSEC_PER_SEC, &old);
	OSIterator *it = lv_gpu_service != NULL ? lv_gpu_service->getClientIterator() : NULL;
	if (it != NULL) {
		OSObject *o;
		while ((o = it->getNextObject()) != NULL) {
			RedwoodGPUUserClient *uc = OSDynamicCast(RedwoodGPUUserClient, o);
			if (uc == NULL) {
				continue;
			}
			IOLockLock(gGPULock);
			for (uint32_t i = 0; i < GPU_KEPT; i++) {
				struct gpu_kept *k = &uc->fKept[i];
				if (k->memory != NULL && now - k->since > old) {
					n++;
					bytes += k->size;
					uc->dropKept(k);
				}
			}
			IOLockUnlock(gGPULock);
		}
		it->release();
	}
	static uint32_t told;
	if (n != 0 && told++ < 50) {
		IOLog("RedwoodGPU: %u kept buffers (%llu KB) let go after %u s unasked for\\n", n, bytes >> 10, GPU_KEPT_SECONDS);
	}
	clock_interval_to_deadline(10, NSEC_PER_SEC, &deadline);
	thread_call_enter_delayed(lv_gpu_age_call, deadline);
}

extern "C" void lv_gpu_bufs(task_t t, const char *name);
''')
sub('''static void
lv_gpu_service_set(IOService *s)
{
	lv_gpu_service = s;
}
''', '''static void
lv_gpu_service_set(IOService *s)
{
	lv_gpu_service = s;
	uint32_t age = 1;                       /* lavender (mk_gpukeptage.py) */
	PE_parse_boot_argn("lv_gpu_keptage", &age, sizeof(age));
	if (age != 0 && lv_gpu_age_call == NULL) {
		lv_gpu_age_call = thread_call_allocate(lv_gpu_kept_age, NULL);
		uint64_t deadline;
		clock_interval_to_deadline(10, NSEC_PER_SEC, &deadline);
		thread_call_enter_delayed(lv_gpu_age_call, deadline);
	}
}
''')
# the age call is defined after lv_gpu_service_set: declare it first
sub('''/* lavender (mk_lvgpubufs.py): the GPU buffers of a client of task t (lv:vmmap) */
static IOService *lv_gpu_service;
''', '''/* lavender (mk_lvgpubufs.py): the GPU buffers of a client of task t (lv:vmmap) */
static IOService *lv_gpu_service;
static thread_call_t lv_gpu_age_call;           /* (mk_gpukeptage.py) */
void lv_gpu_kept_age(thread_call_param_t, thread_call_param_t);
''')
s = s.replace('''/* lavender (mk_gpukeptage.py): every 10 s, kept buffers older than GPU_KEPT_SECONDS go, in every client */
static thread_call_t lv_gpu_age_call;
void lv_gpu_kept_age(thread_call_param_t, thread_call_param_t);
''', '''/* lavender (mk_gpukeptage.py): every 10 s, kept buffers older than GPU_KEPT_SECONDS go, in every client */
''')
if '#include <kern/thread_call.h>' not in s:
    a = '#include <IOKit/IOLib.h>\n'
    assert s.count(a) >= 1
    s = s.replace(a, a + '#include <kern/thread_call.h>           /* lavender (mk_gpukeptage.py) */\n', 1)
open(p, 'w', newline='').write(s)
print('mk_gpukeptage: ok')
