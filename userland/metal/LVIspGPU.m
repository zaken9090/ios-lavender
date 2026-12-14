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
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <sys/sysctl.h>
#include <unistd.h>
#include "lvmtl.h"

int lv_bootarg(const char *name, int def);     /* LVMetalGPU.m */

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
