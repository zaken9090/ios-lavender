#!/usr/bin/env python3
"""lavender: flashlight diagnostics in mediaserverd (boot-arg lv_flashdiag=1, default off).

CMCapture's own logs are off in release iOS. With lv_flashdiag=1 the loader (topaz_inject.c) starts a
thread in mediaserverd that waits for CMCapture's classes and wraps a few methods of the flashlight path
(capture device vendor, capture stream, thermal and power monitors); each call is printed to stderr
("topaz flash: ..."), which sweetstderr=mediaserverd puts in the kernel log.

usage: patch_flashdiag.py work/gpu/topaz_inject.c
"""
import sys

path = sys.argv[1]
s = open(path).read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''__attribute__((constructor))
static void
topaz_inject(void)
{''', r'''/* lavender (userland/gpu/patch_flashdiag.py): flashlight path diagnostics, lv_flashdiag=1 */
#include <objc/runtime.h>
#include <objc/message.h>
#include <pthread.h>
#include <stdlib.h>
#include <dlfcn.h>
#include <mach/mach.h>
#include <string.h>
#include <CoreFoundation/CoreFoundation.h>

static void
fd_desc(CFTypeRef o, char *out, size_t n)
{
	out[0] = 0;
	if (o == NULL) {
		snprintf(out, n, "nil");
		return;
	}
	CFStringRef d = CFCopyDescription(o);
	if (d == NULL || !CFStringGetCString(d, out, (CFIndex)n, kCFStringEncodingUTF8)) {
		snprintf(out, n, "%p", o);
	}
	if (d != NULL) {
		CFRelease(d);
	}
	for (char *p = out; *p; p++) {
		if (*p == '\n') {
			*p = ' ';
		}
	}
}

static IMP fd_o_tmax, fd_o_pmax, fd_o_supp;

/* every class that implements one of the wrapped selectors gets the wrapper; the original is found by class */
struct fd_tab {
	const char *sel;
	IMP wrap;
	int n;
	Class c[16];
	IMP o[16];
};

static IMP
fd_orig(struct fd_tab *t, id self)
{
	for (Class c = object_getClass(self); c != NULL; c = class_getSuperclass(c)) {
		for (int i = 0; i < t->n; i++) {
			if (t->c[i] == c) {
				return t->o[i];
			}
		}
	}
	return NULL;
}

static struct fd_tab fd_t_dev, fd_t_flstream, fd_t_streams, fd_t_setprop, fd_t_reg, fd_t_back;

/* a call that does not come back within 3 s: print the stack of the thread that made it */
struct fd_watch {
	mach_port_t th;
	volatile int done;
	const char *what;
};

static void *
fd_watcher(void *arg)
{
	struct fd_watch *w = arg;
	for (int t = 0; t < 30 && !w->done; t++) {
		usleep(100000);
	}
	if (w->done) {
		free(w);
		return NULL;
	}
	if (thread_suspend(w->th) != KERN_SUCCESS) {
		fprintf(stderr, "topaz flash: %s hangs, thread not suspended\n", w->what);
		return NULL;
	}
	arm_thread_state64_t st;
	mach_msg_type_number_t cnt = ARM_THREAD_STATE64_COUNT;
	if (thread_get_state(w->th, ARM_THREAD_STATE64, (thread_state_t)&st, &cnt) == KERN_SUCCESS) {
		uintptr_t pc = (uintptr_t)arm_thread_state64_get_pc(st) & 0x0000000fffffffffUL;
		uintptr_t lr = (uintptr_t)arm_thread_state64_get_lr(st) & 0x0000000fffffffffUL;
		uintptr_t fp = (uintptr_t)arm_thread_state64_get_fp(st);
		uintptr_t f[24];
		int n = 0;
		f[n++] = pc;
		f[n++] = lr;
		for (int i = 0; i < 20 && fp != 0 && (fp & 7) == 0; i++) {
			uintptr_t *p = (uintptr_t *)fp;
			uintptr_t ret = p[1] & 0x0000000fffffffffUL;
			if (ret == 0) {
				break;
			}
			f[n++] = ret;
			fp = p[0];
		}
		for (int i = 0; i < n; i++) {
			Dl_info di;
			memset(&di, 0, sizeof(di));
			dladdr((void *)f[i], &di);
			const char *img = di.dli_fname ? strrchr(di.dli_fname, '/') : NULL;
			fprintf(stderr, "topaz flash: %s hangs: #%d %s %s+%#lx (image+%#lx)\n", w->what, i, img ? img + 1 : "?",
			    di.dli_sname ? di.dli_sname : "?", di.dli_saddr ? (unsigned long)(f[i] - (uintptr_t)di.dli_saddr) : 0UL,
			    di.dli_fbase ? (unsigned long)(f[i] - (uintptr_t)di.dli_fbase) : 0UL);
		}
	}
	thread_resume(w->th);
	return NULL;
}

static struct fd_watch *
fd_watch_start(const char *what)
{
	struct fd_watch *w = calloc(1, sizeof(*w));
	pthread_t t;
	w->th = mach_thread_self();
	w->what = what;
	pthread_create(&t, NULL, fd_watcher, w);
	pthread_detach(t);
	return w;
}

static int
fd_reg(id self, SEL sel, int pid, id desc, int prio, char steal, char share, id handler)
{
	char a[160];
	fd_desc((CFTypeRef)desc, a, sizeof(a));
	fprintf(stderr, "topaz flash: registerClient pid %d %s priority %d steal %d share %d: enter\n", pid, a, prio, steal, share);
	struct fd_watch *w = fd_watch_start("registerClient");
	int r = ((int (*)(id, SEL, int, id, int, char, char, id))fd_orig(&fd_t_reg, self))(self, sel, pid, desc, prio, steal,
	    share, handler);
	w->done = 1;
	fprintf(stderr, "topaz flash: registerClient -> %d\n", r);
	return r;
}

static void
fd_back(id self, SEL sel, id dev, int client, char inform)
{
	fprintf(stderr, "topaz flash: takeBackDevice %p client %d inform %d\n", (void *)dev, client, inform);
	((void (*)(id, SEL, id, int, char))fd_orig(&fd_t_back, self))(self, sel, dev, client, inform);
}
#define fd_o_dev fd_orig(&fd_t_dev, self)
#define fd_o_flstream fd_orig(&fd_t_flstream, self)
#define fd_o_streams fd_orig(&fd_t_streams, self)
#define fd_o_setprop fd_orig(&fd_t_setprop, self)
#define FD_CLS class_getName(object_getClass(self))

static id
fd_dev(id self, SEL sel, int client, char inform, int *err)
{
	id r = ((id (*)(id, SEL, int, char, int *))fd_o_dev)(self, sel, client, inform, err);
	fprintf(stderr, "topaz flash: %s copyDeviceForClient %d -> %p err %d\n", FD_CLS, client, (void *)r, err ? *err : 0);
	return r;
}

static id
fd_flstream(id self, SEL sel, int pos, int type, id dev)
{
	id r = ((id (*)(id, SEL, int, int, id))fd_o_flstream)(self, sel, pos, type, dev);
	fprintf(stderr, "topaz flash: %s copyStreamForFlashlight position %d type %d device %p -> %p\n", FD_CLS, pos, type,
	    (void *)dev, (void *)r);
	return r;
}

static id
fd_streams(id self, SEL sel, id pos, id types, char loss, id dev, char ctl, int *err)
{
	id r = ((id (*)(id, SEL, id, id, char, id, char, int *))fd_o_streams)(self, sel, pos, types, loss, dev, ctl, err);
	char a[256], b[256], c[512];
	fd_desc((CFTypeRef)pos, a, sizeof(a));
	fd_desc((CFTypeRef)types, b, sizeof(b));
	fd_desc((CFTypeRef)r, c, sizeof(c));
	fprintf(stderr, "topaz flash: copyStreams positions %s types %s control %d -> %s err %d\n", a, b, ctl, c,
	    err ? *err : 0);
	return r;
}

static int
fd_setprop(id self, SEL sel, id key, id value)
{
	int r = ((int (*)(id, SEL, id, id))fd_o_setprop)(self, sel, key, value);
	char a[128], b[128];
	fd_desc((CFTypeRef)key, a, sizeof(a));
	fd_desc((CFTypeRef)value, b, sizeof(b));
	fprintf(stderr, "topaz flash: %s %p setProperty %s = %s -> %d\n", FD_CLS, (void *)self, a, b, r);
	return r;
}

static id
fd_supp(id self, SEL sel)
{
	id r = ((id (*)(id, SEL))fd_o_supp)(self, sel);
	static int n;
	if (n++ < 4) {
		char a[64];
		snprintf(a, sizeof(a), "%ld", r ? (long)CFDictionaryGetCount((CFDictionaryRef)r) : -1L);
		CFStringRef k = CFStringCreateWithCString(NULL, "TorchLevel", kCFStringEncodingUTF8);
		int has = r != NULL && CFGetTypeID(r) == CFDictionaryGetTypeID() && CFDictionaryContainsKey((CFDictionaryRef)r, k);
		CFRelease(k);
		fprintf(stderr, "topaz flash: stream %p supportedProperties: %s keys, TorchLevel %s\n", (void *)self, a,
		    has ? "yes" : "no");
	}
	return r;
}

static float
fd_tmax(id self, SEL sel)
{
	float r = ((float (*)(id, SEL))fd_o_tmax)(self, sel);
	Dl_info di;
	void *ra = __builtin_return_address(0);
	memset(&di, 0, sizeof(di));
	dladdr(ra, &di);
	fprintf(stderr, "topaz flash: thermal maxTorchLevel %.3f (from %s+%#lx)\n", (double)r, di.dli_sname ? di.dli_sname : "?",
	    di.dli_saddr ? (unsigned long)((char *)ra - (char *)di.dli_saddr) : 0UL);
	return r;
}

static float
fd_pmax(id self, SEL sel)
{
	float r = ((float (*)(id, SEL))fd_o_pmax)(self, sel);
	fprintf(stderr, "topaz flash: power maxTorchLevel %.3f\n", (double)r);
	return r;
}

static IMP fd_o_attr[8];
static Class fd_attr_cls[8];
static int fd_nattr;

static int
fd_attr(id self, SEL sel, id key, id *out)
{
	IMP o = NULL;
	for (int i = 0; i < fd_nattr; i++) {
		for (Class c = object_getClass(self); c != NULL; c = class_getSuperclass(c)) {
			if (c == fd_attr_cls[i]) {
				o = fd_o_attr[i];
				break;
			}
		}
		if (o != NULL) {
			break;
		}
	}
	int r = o ? ((int (*)(id, SEL, id, id *))o)(self, sel, key, out) : -1;
	char a[160], b[160];
	fd_desc((CFTypeRef)key, a, sizeof(a));
	fd_desc(out ? (CFTypeRef)*out : NULL, b, sizeof(b));
	fprintf(stderr, "topaz flash: %s copyAttribute %s -> %d value %s\n", class_getName(object_getClass(self)), a, r, b);
	return r;
}

static void
fd_hook_attr(void)
{
	SEL s = sel_registerName("copyAttributeForKey:withValueOut:");
	int n = objc_getClassList(NULL, 0);
	Class *all = malloc(sizeof(Class) * (size_t)n);
	n = objc_getClassList(all, n);
	for (int i = 0; i < n && fd_nattr < 8; i++) {
		Method m = NULL;
		unsigned cnt = 0;
		Method *ml = class_copyMethodList(all[i], &cnt);
		for (unsigned j = 0; j < cnt; j++) {
			if (method_getName(ml[j]) == s) {
				m = ml[j];
			}
		}
		free(ml);
		if (m != NULL) {
			fd_attr_cls[fd_nattr] = all[i];
			fd_o_attr[fd_nattr++] = method_setImplementation(m, (IMP)fd_attr);
			fprintf(stderr, "topaz flash: wrapped -[%s copyAttributeForKey:withValueOut:]\n", class_getName(all[i]));
		}
	}
	free(all);
}

static void
fd_hook_all(struct fd_tab **tabs, int nt)
{
	int n = objc_getClassList(NULL, 0);
	Class *all = malloc(sizeof(Class) * (size_t)n);
	n = objc_getClassList(all, n);
	for (int i = 0; i < n; i++) {
		unsigned cnt = 0;
		Method *ml = class_copyMethodList(all[i], &cnt);
		for (unsigned j = 0; j < cnt; j++) {
			for (int k = 0; k < nt; k++) {
				struct fd_tab *t = tabs[k];
				if (method_getName(ml[j]) == sel_registerName(t->sel) && t->n < 16) {
					t->c[t->n] = all[i];
					t->o[t->n++] = method_setImplementation(ml[j], t->wrap);
					fprintf(stderr, "topaz flash: wrapped -[%s %s]\n", class_getName(all[i]), t->sel);
				}
			}
		}
		free(ml);
	}
	free(all);
}

static int
fd_hook(const char *cls, const char *sel, IMP imp, IMP *orig)
{
	Class c = objc_getClass(cls);
	Method m = c ? class_getInstanceMethod(c, sel_registerName(sel)) : NULL;
	if (m == NULL) {
		return 0;
	}
	*orig = method_setImplementation(m, imp);
	return 1;
}

/* SpringBoard side: AVFlashlight (AVFCapture) */
static IMP fd_o_avset, fd_o_avon, fd_o_avavail;

static char
fd_avset(id self, SEL sel, float level, id *err)
{
	fprintf(stderr, "topaz flash: AVFlashlight setFlashlightLevel %.3f: enter\n", (double)level);
	char r = ((char (*)(id, SEL, float, id *))fd_o_avset)(self, sel, level, err);
	char e[200];
	fd_desc(err ? (CFTypeRef)*err : NULL, e, sizeof(e));
	fprintf(stderr, "topaz flash: AVFlashlight setFlashlightLevel %.3f -> %d error %s\n", (double)level, r, r ? "-" : e);
	return r;
}

static char
fd_avon(id self, SEL sel, id *err)
{
	char r = ((char (*)(id, SEL, id *))fd_o_avon)(self, sel, err);
	char e[200];
	fd_desc(err ? (CFTypeRef)*err : NULL, e, sizeof(e));
	fprintf(stderr, "topaz flash: AVFlashlight turnPowerOn -> %d error %s\n", r, r ? "-" : e);
	return r;
}

static char
fd_avavail(id self, SEL sel)
{
	char r = ((char (*)(id, SEL))fd_o_avavail)(self, sel);
	static int n;
	if (n++ < 6) {
		fprintf(stderr, "topaz flash: AVFlashlight isAvailable -> %d\n", r);
	}
	return r;
}

static void *
fd_thread(void *arg)
{
	(void)arg;
	static int once;
	if (__sync_fetch_and_add(&once, 1) != 0) {
		return NULL;
	}
	int av = 0, cm = 0;
	for (int i = 0; i < 600 && !(av && cm); i++) {
		if (!av && objc_getClass("AVFlashlight") != NULL) {
			int n = 0;
			n += fd_hook("AVFlashlight", "setFlashlightLevel:withError:", (IMP)fd_avset, &fd_o_avset);
			n += fd_hook("AVFlashlight", "turnPowerOnWithError:", (IMP)fd_avon, &fd_o_avon);
			n += fd_hook("AVFlashlight", "isAvailable", (IMP)fd_avavail, &fd_o_avavail);
			fprintf(stderr, "topaz flash: %d of 3 AVFlashlight methods wrapped after %d ms\n", n, i * 200);
			av = 1;
		}
		if (!cm && objc_getClass("BWFigCaptureDeviceVendor") != NULL && objc_getClass("BWFigCaptureStream") != NULL) {
			cm = 1;
			int n = 0;
			fd_t_dev.sel = "copyDeviceForClient:informClientWhenDeviceAvailableAgain:error:";
			fd_t_dev.wrap = (IMP)fd_dev;
			fd_t_flstream.sel = "copyStreamForFlashlightWithPosition:deviceType:forDevice:";
			fd_t_flstream.wrap = (IMP)fd_flstream;
			fd_t_streams.sel = "_copyStreamsWithPositions:deviceTypes:allowsStreamControlLoss:forDevice:requestControl:error:";
			fd_t_streams.wrap = (IMP)fd_streams;
			fd_t_setprop.sel = "setProperty:value:";
			fd_t_setprop.wrap = (IMP)fd_setprop;
			fd_t_reg.sel = "registerClientWithPID:clientDescription:clientPriority:canStealFromClientsWithSamePriority:"
			    "deviceSharingWithOtherClientsAllowed:deviceAvailabilityChangedHandler:";
			fd_t_reg.wrap = (IMP)fd_reg;
			fd_t_back.sel = "takeBackDevice:forClient:informClientWhenDeviceAvailableAgain:";
			fd_t_back.wrap = (IMP)fd_back;
			struct fd_tab *tabs[] = { &fd_t_dev, &fd_t_flstream, &fd_t_streams, &fd_t_setprop, &fd_t_reg, &fd_t_back };
			fd_hook_all(tabs, 6);
			n += 4;
			n += fd_hook("BWFigCaptureStream", "supportedProperties", (IMP)fd_supp, &fd_o_supp);
			n += fd_hook("FigCaptureThermalMonitor", "maxTorchLevel", (IMP)fd_tmax, &fd_o_tmax);
			n += fd_hook("FigCapturePowerMonitor", "maxTorchLevel", (IMP)fd_pmax, &fd_o_pmax);
			fd_hook_attr();
			fprintf(stderr, "topaz flash: %d of 7 methods wrapped after %d ms\n", n, i * 200);
		}
		usleep(200000);
	}
	fprintf(stderr, "topaz flash: AVFlashlight %s, CMCapture %s\n", av ? "wrapped" : "never seen", cm ? "wrapped" : "never seen");
	return NULL;
}

__attribute__((constructor))
static void
topaz_inject(void)
{''')

sub('''		if (sysctlbyname("kern.bootargs", soft + 1, &ssize, NULL, 0) == 0 && lv_gl_soft(name, soft)) {''',
    '''		if (strcmp(name, "SpringBoard") == 0 || strcmp(name, "mediaserverd") == 0) {
			char fdb[1024] = " ";
			size_t fs = sizeof(fdb) - 2;
			if (sysctlbyname("kern.bootargs", fdb + 1, &fs, NULL, 0) == 0 && strstr(fdb, " lv_flashdiag=1") != NULL) {
				pthread_t t;
				pthread_create(&t, NULL, fd_thread, NULL);
				pthread_detach(t);
			}
		}
		if (sysctlbyname("kern.bootargs", soft + 1, &ssize, NULL, 0) == 0 && lv_gl_soft(name, soft)) {''')
open(path, 'w').write(s)
print('patch_flashdiag: ok')
