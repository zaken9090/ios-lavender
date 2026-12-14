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

static IMP lvaf_orig_manual, lvaf_orig_internal, lvaf_orig_service, lvaf_orig_auto;
static int lvaf_last_mfid = -1;

static int
lvaf_manual(id self, SEL cmd, float pos, int req)
{
	fprintf(stderr, "LVAF: setFocusModeManualWithLensPosition %f requestID %d (af processor %p)\n", pos, req,
	    [self respondsToSelector:@selector(_autofocusProcessor)] ?
	    (__bridge void *)((id (*)(id, SEL))objc_msgSend)(self, @selector(_autofocusProcessor)) : NULL);
	int r = ((int (*)(id, SEL, float, int))lvaf_orig_manual)(self, cmd, pos, req);
	fprintf(stderr, "LVAF: setFocusModeManualWithLensPosition -> %d\n", r);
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
