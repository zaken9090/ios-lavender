/*
 * lavender (xnu 1454): the camera frames' conversion on the GPU, mediaserverd's side.
 *
 * With boot-arg lv_isp_gpu=1 the kernel's ISP emulation (LavenderIsp.cpp) posts each camera frame as a job: the raw
 * buffer's surface, the crop, the frame's colour tables and the output surfaces. A thread here waits for the jobs
 * (AppleH10CamIn user client, selector 90, a second at most each call), converts on the Adreno through lvmtl
 * (lvmtl_isp_convert in libOSMesa.8.dylib) and answers (selector 91: seq, 0 = done). The connection stays open for
 * the life of the process (closing one of mediaserverd's connections stops the frames).
 */
#import <Foundation/Foundation.h>
#include <IOKit/IOKitLib.h>
#include <mach/mach.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <sys/sysctl.h>
#include <unistd.h>
#include "lvmtl.h"

int lv_bootarg(const char *name, int def);     /* LVMetalGPU.m */

/* (diag) the busiest threads of this process since the last call, by name and CPU % */
static void
lvisp_top(uint64_t wall_us)
{
	static struct {
		uint64_t id, us;
	} last[256];
	static unsigned nlast;
	thread_act_array_t th;
	mach_msg_type_number_t n = 0;
	if (task_threads(mach_task_self(), &th, &n) != KERN_SUCCESS) {
		return;
	}
	struct {
		uint64_t id, us, d;
		char name[64];
	} cur[256];
	unsigned nc = 0;
	for (mach_msg_type_number_t i = 0; i < n; i++) {
		thread_extended_info_data_t ei;
		mach_msg_type_number_t c = THREAD_EXTENDED_INFO_COUNT;
		thread_identifier_info_data_t ii;
		mach_msg_type_number_t ci = THREAD_IDENTIFIER_INFO_COUNT;
		if (nc < 256 && thread_info(th[i], THREAD_EXTENDED_INFO, (thread_info_t)&ei, &c) == KERN_SUCCESS &&
		    thread_info(th[i], THREAD_IDENTIFIER_INFO, (thread_info_t)&ii, &ci) == KERN_SUCCESS) {
			cur[nc].id = ii.thread_id;
			cur[nc].us = (ei.pth_user_time + ei.pth_system_time) / 1000;
			cur[nc].d = cur[nc].us;
			for (unsigned k = 0; k < nlast; k++) {
				if (last[k].id == cur[nc].id) {
					cur[nc].d = cur[nc].us - last[k].us;
				}
			}
			strlcpy(cur[nc].name, ei.pth_name, sizeof(cur[nc].name));
			nc++;
		}
		mach_port_deallocate(mach_task_self(), th[i]);
	}
	vm_deallocate(mach_task_self(), (vm_address_t)th, n * sizeof(thread_act_t));
	char line[512];
	int len = snprintf(line, sizeof(line), "LVIsp: threads over %llu ms:", wall_us / 1000);
	for (unsigned r = 0; r < 6; r++) {
		unsigned best = nc;
		for (unsigned i = 0; i < nc; i++) {
			if (cur[i].d != ~0ull && (best == nc || cur[i].d > cur[best].d)) {
				best = i;
			}
		}
		if (best == nc || cur[best].d == 0) {
			break;
		}
		len += snprintf(line + len, sizeof(line) - len, " [%llx %s] %llu%%", cur[best].id, cur[best].name,
		    wall_us ? cur[best].d * 100 / wall_us : 0);
		cur[best].d = ~0ull;
		if (len >= (int)sizeof(line) - 1) {
			break;
		}
	}
	fprintf(stderr, "%s\n", line);
	/* (diag) where the busiest one is: 40 looks at its pc and lr, 5 ms apart */
	uint64_t hot = 0, hd = 0;
	for (unsigned k = 0; k < nc; k++) {
		uint64_t d0 = cur[k].us;
		for (unsigned q = 0; q < nlast; q++) {
			if (last[q].id == cur[k].id) {
				d0 = cur[k].us - last[q].us;
			}
		}
		if (d0 > hd) {
			hd = d0;
			hot = cur[k].id;
		}
	}
	if (task_threads(mach_task_self(), &th, &n) == KERN_SUCCESS) {
		thread_act_t ht = MACH_PORT_NULL;
		for (mach_msg_type_number_t i = 0; i < n; i++) {
			thread_identifier_info_data_t ii;
			mach_msg_type_number_t ci = THREAD_IDENTIFIER_INFO_COUNT;
			if (ht == MACH_PORT_NULL && thread_info(th[i], THREAD_IDENTIFIER_INFO, (thread_info_t)&ii, &ci) == KERN_SUCCESS &&
			    ii.thread_id == hot) {
				ht = th[i];
			} else {
				mach_port_deallocate(mach_task_self(), th[i]);
			}
		}
		vm_deallocate(mach_task_self(), (vm_address_t)th, n * sizeof(thread_act_t));
		for (unsigned smp = 0; ht != MACH_PORT_NULL && smp < 40; smp++) {
			arm_thread_state64_t st;
			mach_msg_type_number_t sc = ARM_THREAD_STATE64_COUNT;
			if (thread_suspend(ht) == KERN_SUCCESS) {
				kern_return_t kr = thread_get_state(ht, ARM_THREAD_STATE64, (thread_state_t)&st, &sc);
				char ln[900];
				ln[0] = 0;
				if (kr == KERN_SUCCESS && smp % 8 == 0) {
					/* pc, lr and 8 frames of the fp chain, as image+offset (the shared cache has no names here) */
					uint64_t pcs[10];
					unsigned np = 0;
					pcs[np++] = arm_thread_state64_get_pc(st);
					pcs[np++] = arm_thread_state64_get_lr(st);
					uint64_t fp = arm_thread_state64_get_fp(st);
					for (unsigned d = 0; d < 8 && fp != 0 && (fp & 7) == 0; d++) {
						uint64_t fr[2];
						vm_size_t got = 0;
						if (vm_read_overwrite(mach_task_self(), fp, 16, (vm_address_t)fr, &got) != KERN_SUCCESS || got != 16) {
							break;
						}
						pcs[np++] = fr[1] & 0x0000000fffffffffull;
						fp = fr[0];
					}
					int l = snprintf(ln, sizeof(ln), "LVIsp: hot %llx:", hot);
					for (unsigned q = 0; q < np && l < (int)sizeof(ln) - 60; q++) {
						Dl_info a = { 0 };
						dladdr((void *)pcs[q], &a);
						const char *fn = a.dli_fname ? strrchr(a.dli_fname, '/') : NULL;
						l += snprintf(ln + l, sizeof(ln) - l, " %s+%#llx", fn ? fn + 1 : "?",
						    a.dli_fbase ? (unsigned long long)(pcs[q] - (uint64_t)a.dli_fbase) : (unsigned long long)pcs[q]);
					}
				}
				thread_resume(ht);
				if (ln[0]) {
					fprintf(stderr, "%s\n", ln);
				}
			}
			usleep(5000);
		}
		if (ht != MACH_PORT_NULL) {
			mach_port_deallocate(mach_task_self(), ht);
		}
	}
	nlast = nc;
	for (unsigned i = 0; i < nc; i++) {
		last[i].id = cur[i].id;
		last[i].us = cur[i].us;
	}
}

static void *
lvisp_thread(void *arg)
{
	(void)arg;
	void *h = dlopen("/usr/lib/libOSMesa.8.dylib", RTLD_NOW | RTLD_LOCAL);
	int (*init)(void) = h ? (int (*)(void))dlsym(h, "lvmtl_init") : NULL;
	int (*conv)(const struct lvmtl_isp_job *) = h ? (int (*)(const struct lvmtl_isp_job *))dlsym(h, "lvmtl_isp_convert") : NULL;
	if (init == NULL || conv == NULL || !init()) {
		fprintf(stderr, "LVIsp: no GPU (lvmtl %p, convert %p)\n", init, conv);
		return NULL;
	}
	io_service_t svc = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("AppleH10CamIn"));
	io_connect_t c = IO_OBJECT_NULL;
	kern_return_t kr = svc != IO_OBJECT_NULL ? IOServiceOpen(svc, mach_task_self(), 0, &c) : KERN_FAILURE;
	if (svc != IO_OBJECT_NULL) {
		IOObjectRelease(svc);
	}
	if (kr != KERN_SUCCESS) {
		fprintf(stderr, "LVIsp: no AppleH10CamIn connection (%#x)\n", kr);
		return NULL;
	}
	fprintf(stderr, "LVIsp: waiting for camera frames\n");
	static struct lvmtl_isp_job job;
	unsigned n = 0, bad = 0;
	uint64_t top_t = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
	pthread_setname_np("lv-isp-gpu");
	for (;;) {
		size_t sz = sizeof(job);
		kr = IOConnectCallStructMethod(c, 90, NULL, 0, &job, &sz);
		if (kr != KERN_SUCCESS || sz < sizeof(job) || job.magic != 0x4c564a31) {
			if (kr != kIOReturnTimeout && bad++ < 8) {
				fprintf(stderr, "LVIsp: wait: %#x (%zu bytes)\n", kr, sz);
				usleep(100000);
			}
			continue;
		}
		uint64_t t0 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
		int r = conv(&job);
		uint64_t us = (clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - t0) / 1000;
		uint64_t a[2] = { job.seq, (uint64_t)r };
		(void)IOConnectCallScalarMethod(c, 91, a, 2, NULL, NULL);
		if (n % 150 == 149) {
			uint64_t t = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
			lvisp_top((t - top_t) / 1000);
			top_t = t;
		}
		if (n++ % 300 == 0 || n < 12 || (r != 0 && bad++ < 16)) {
			fprintf(stderr, "LVIsp: frame %u: %ux%u x%u -> %d in %llu us\n", job.seq, job.W, job.H, job.nout, r, us);
		}
	}
	return NULL;
}

__attribute__((constructor)) static void
lvisp_start(void)
{
	if (strcmp(getprogname(), "mediaserverd") != 0 || lv_bootarg("lv_isp_gpu", 0) == 0) {
		return;
	}
	pthread_t t;
	pthread_attr_t at;
	pthread_attr_init(&at);
	pthread_attr_setdetachstate(&at, PTHREAD_CREATE_DETACHED);
	struct sched_param sp = { .sched_priority = 47 };
	pthread_attr_setschedparam(&at, &sp);
	if (pthread_create(&t, &at, lvisp_thread, NULL) == 0) {
		fprintf(stderr, "LVIsp: helper thread started\n");
	}
	pthread_attr_destroy(&at);
}
