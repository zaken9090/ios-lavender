/*
 * lavender: DIAG - a trace of iOS's autofocus requests inside mediaserverd (boot-arg lv_aftrace=1).
 *
 * The Camera app's time-lapse waits for a focus lock that never completes, and iOS's autofocus processor never
 * sends the ISP a focus command (no 0x702 / 0x8415 / 0x840f in any run). The processor lives in CMCapture as
 * private C code; its entry points from BWFigVideoCaptureDevice are Objective-C methods. LVMetal is loaded into
 * mediaserverd anyway, so with lv_aftrace=1 it swaps in logging wrappers (method_setImplementation - no code
 * is patched) around:
 *   -[BWFigVideoCaptureDevice setFocusModeManualWithLensPosition:requestID:]
 *   -[BWFigVideoCaptureDevice setFocusModeAutoWithRect:restrictToRect:continuous:smooth:...] (arguments not shown)
 *   -[BWFigVideoCaptureDevice _setAutofocusProcessorPropertyInternal:propertyValue:]
 *   -[BWFigVideoCaptureDevice _serviceCompletedRequestNotifications:] (when the manual focus command ID changes)
 * and prints them on standard error (boot-arg sweetstderr=mediase to see them). Without the boot-arg nothing
 * changes. Not for the final solution.
 */
#import <Foundation/Foundation.h>
#include <objc/runtime.h>
#include <objc/message.h>
#include <mach-o/dyld.h>
#include <sys/sysctl.h>
#include <string.h>
#include <stdio.h>
#include <dlfcn.h>
#include <dispatch/dispatch.h>

static IMP lvaf_orig_manual, lvaf_orig_internal, lvaf_orig_service, lvaf_orig_auto;
static int lvaf_last_mfid = -1;

/* the autofocus processor's state (CMBaseObjectGetDerivedStorage): fields FigImageControl_Focus works with */
static void
lvaf_dump(const char *when, void *proc)
{
	static void *(*storage)(void *);
	if (storage == NULL) {
		storage = (void *(*)(void *))dlsym(RTLD_DEFAULT, "CMBaseObjectGetDerivedStorage");
	}
	if (proc == NULL || storage == NULL) {
		return;
	}
	const uint8_t *s = (const uint8_t *)storage(proc);
	if (s == NULL) {
		return;
	}
	uint32_t w[8];
	memcpy(&w[0], s + 0x1dbc, 4);   /* mode (4 manual) */
	memcpy(&w[1], s + 0x1dc0, 4);
	memcpy(&w[2], s + 0x1ddc, 4);   /* manual position */
	memcpy(&w[3], s + 0x1de0, 4);
	memcpy(&w[4], s + 0x1de4, 4);   /* request ID */
	memcpy(&w[5], s + 0x157c, 4);   /* history ring index (moves per processed frame) */
	memcpy(&w[6], s + 0x1da8, 4);   /* last AF status seen */
	memcpy(&w[7], s + 0x28c, 4);
	fprintf(stderr, "LVAF: %s: mode %u/%u pos %d/%d req %u ring %u afstatus %u f28c %u | b51 %u b58 %u done %u,%u,%u,%u,%u,%u "
	    "caps 200-20a %u%u%u%u%u%u%u%u%u%u%u locked %u\n", when, w[0], w[1], (int)w[2], (int)w[3], w[4], w[5], w[6], w[7],
	    s[0x51], s[0x58], s[0x1d9c], s[0x1d9d], s[0x1d9e], s[0x1d9f], s[0x1da0], s[0x1da1],
	    s[0x200], s[0x201], s[0x202], s[0x203], s[0x204], s[0x205], s[0x206], s[0x207], s[0x208], s[0x209], s[0x20a],
	    s[0x2061]);
}

static int
lvaf_manual(id self, SEL cmd, float pos, int req)
{
	fprintf(stderr, "LVAF: setFocusModeManualWithLensPosition %f requestID %d (af processor %p)\n", pos, req,
	    [self respondsToSelector:@selector(_autofocusProcessor)] ?
	    (__bridge void *)((id (*)(id, SEL))objc_msgSend)(self, @selector(_autofocusProcessor)) : NULL);
	void *proc = [self respondsToSelector:@selector(_autofocusProcessor)] ?
	    (__bridge void *)((id (*)(id, SEL))objc_msgSend)(self, @selector(_autofocusProcessor)) : NULL;
	lvaf_dump("before", proc);
	static int shown;
	if (!shown++ && [self respondsToSelector:@selector(captureStream)]) {
		id st = ((id (*)(id, SEL))objc_msgSend)(self, @selector(captureStream));
		int err = 0;
		id sp = nil;
		if ([st respondsToSelector:@selector(copyProperty:error:)]) {
			sp = (__bridge_transfer id)((void *(*)(id, SEL, id, int *))objc_msgSend)(st, @selector(copyProperty:error:),
			    @"SupportedProperties", &err);
		}
		fprintf(stderr, "LVAF: stream %s supported properties: %lu (err %d)\n", [[[st class] description] UTF8String],
		    [sp isKindOfClass:[NSDictionary class]] ? (unsigned long)[(NSDictionary *)sp count] : 0UL, err);
		for (NSString *k in @[ @"LockAFNow", @"ManualFocusNow", @"FocusNow", @"AutoFocusNow", @"ContinuousAutoFocusNow",
		         @"PeakTrackingFocusNow", @"AFSearchPositions", @"ExposureBias", @"LockLTMNow", @"AFWindowParams" ]) {
			id v = [sp isKindOfClass:[NSDictionary class]] ? ((NSDictionary *)sp)[k] : nil;
			NSString *d = [[v description] stringByReplacingOccurrencesOfString:@"\n" withString:@" "];
			fprintf(stderr, "LVAF:   %s = %.160s\n", [k UTF8String], v ? [d UTF8String] : "(none)");
		}
	}
	int r = ((int (*)(id, SEL, float, int))lvaf_orig_manual)(self, cmd, pos, req);
	fprintf(stderr, "LVAF: setFocusModeManualWithLensPosition -> %d\n", r);
	if (proc != NULL) {
		CFRetain(proc);
		dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 500 * NSEC_PER_MSEC), dispatch_get_global_queue(0, 0), ^{
			lvaf_dump("+0.5 s", proc);
		});
		dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2000 * NSEC_PER_MSEC), dispatch_get_global_queue(0, 0), ^{
			lvaf_dump("+2 s", proc);
		});
		dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 6000 * NSEC_PER_MSEC), dispatch_get_global_queue(0, 0), ^{
			lvaf_dump("+6 s", proc);
			CFRelease(proc);
		});
	}
	return r;
}

static int
lvaf_internal(id self, SEL cmd, id key, id value)
{
	int r = ((int (*)(id, SEL, id, id))lvaf_orig_internal)(self, cmd, key, value);
	NSString *d = [[value description] stringByReplacingOccurrencesOfString:@"\n" withString:@" "];
	fprintf(stderr, "LVAF: af processor property %s = %.200s -> %d\n", [[key description] UTF8String], [d UTF8String], r);
	return r;
}

static void
lvaf_service(id self, SEL cmd, id md)
{
	if ([md isKindOfClass:[NSDictionary class]]) {
		id v = ((NSDictionary *)md)[@"ManualFocusCommandID"];
		int id_ = v != nil ? [v intValue] : -2;
		if (id_ != lvaf_last_mfid) {
			fprintf(stderr, "LVAF: frame metadata ManualFocusCommandID %d (was %d)\n", id_, lvaf_last_mfid);
			lvaf_last_mfid = id_;
		}
	}
	((void (*)(id, SEL, id))lvaf_orig_service)(self, cmd, md);
}

static void
lvaf_hook(Class c, const char *name, IMP mine, IMP *orig)
{
	if (*orig != NULL) {
		return;
	}
	Method m = class_getInstanceMethod(c, sel_registerName(name));
	if (m == NULL) {
		fprintf(stderr, "LVAF: no %s\n", name);
		return;
	}
	fprintf(stderr, "LVAF: hook %s (%s)\n", name, method_getTypeEncoding(m));
	*orig = method_setImplementation(m, mine);
}

static void
lvaf_try(void)
{
	Class c = objc_getClass("BWFigVideoCaptureDevice");
	if (c == Nil) {
		return;
	}
	lvaf_hook(c, "setFocusModeManualWithLensPosition:requestID:", (IMP)lvaf_manual, &lvaf_orig_manual);
	lvaf_hook(c, "_setAutofocusProcessorPropertyInternal:propertyValue:", (IMP)lvaf_internal, &lvaf_orig_internal);
	lvaf_hook(c, "_serviceCompletedRequestNotifications:", (IMP)lvaf_service, &lvaf_orig_service);
	(void)lvaf_orig_auto;
}

static void
lvaf_added(const struct mach_header *mh, intptr_t slide)
{
	(void)mh;
	(void)slide;
	if (lvaf_orig_manual == NULL) {
		lvaf_try();
	}
}

__attribute__((constructor)) static void
lvaf_init(void)
{
	char args[1024] = "";
	size_t len = sizeof(args) - 1;
	if (strcmp(getprogname(), "mediaserverd") != 0 || sysctlbyname("kern.bootargs", args, &len, NULL, 0) != 0) {
		return;
	}
	args[len] = 0;
	if (strstr(args, "lv_aftrace=1") == NULL) {
		return;
	}
	fprintf(stderr, "LVAF: tracing autofocus requests\n");
	lvaf_try();
	_dyld_register_func_for_add_image(lvaf_added);
}
