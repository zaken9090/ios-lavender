/*
 * lavender: METAL-PLAN stage 1 - the Metal driver bundle (/System/Library/Extensions/LVMetal.bundle).
 *
 * The kernel names it on the IOAcceleratorES service (xnu 1226: boot-args lv_metal_plugin=LVMetal,
 * lv_metal_class=LVMetalDevice). Metal then loads this bundle and makes an LVMetalDevice. A device is given only
 * to the processes in boot-arg lv_metal_procs (comma list, default AegirPoster,SpringBoard); everywhere else the init
 * answers nil and the process stays on its GL path as before.
 *
 * Stage 1a (this file): find out what Metal and its users ask of a device. Every message the class does not
 * implement is written to stderr ("LVMetal: -selector") and answered with nil/0, so a process walks on
 * instead of dying at the first unknown selector. Boot-arg sweetstderr=PROCESS shows those lines.
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <objc/runtime.h>
#import <objc/message.h>
#import <QuartzCore/QuartzCore.h>
#import "LVMetalObjects.h"
#import "LVMetalGPU.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <sys/sysctl.h>
#include <execinfo.h>
#include <dlfcn.h>
#include <CoreGraphics/CoreGraphics.h>
#include <dispatch/dispatch.h>

static char lv_procs[256];

static BOOL
lv_metal_allowed(void)
{
	static int known = -1;
	if (known >= 0) {
		return known;
	}
	char args[1024] = "";
	size_t len = sizeof(args) - 1;
	strlcpy(lv_procs, "AegirPoster,SpringBoard", sizeof(lv_procs));
	if (sysctlbyname("kern.bootargs", args, &len, NULL, 0) == 0) {
		args[len] = 0;
		const char *p = strstr(args, "lv_metal_procs=");
		if (p != NULL) {
			p += strlen("lv_metal_procs=");
			size_t n = strcspn(p, " ");
			if (n >= sizeof(lv_procs)) {
				n = sizeof(lv_procs) - 1;
			}
			memcpy(lv_procs, p, n);
			lv_procs[n] = 0;
		}
	}
	const char *me = getprogname();
	known = 0;
	char list[256];
	strlcpy(list, lv_procs, sizeof(list));
	for (char *save = NULL, *t = strtok_r(list, ",", &save); t != NULL; t = strtok_r(NULL, ",", &save)) {
		/* (~text: every process whose name has it, e.g. ~Poster: the posters and PosterBoard; boot-args stop at 608) */
		if (strcmp(t, me) == 0 || strcmp(t, "*") == 0 || (t[0] == '~' && t[1] != 0 && strstr(me, t + 1) != NULL)) {
			known = 1;
		}
	}
	fprintf(stderr, "LVMetal: %s %s a device (lv_metal_procs=%s)\n", me, known ? "gets" : "does not get", lv_procs);
	return known;
}

@interface LVMetalDeviceImpl : NSObject <MTLDevice>
@end

/*
 * Boot-arg lv_metal_calog=1: who makes the textures on IOSurfaces and how a frame is handed to CoreAnimation
 * (CAMetalLayer -nextDrawable, CAMetalDrawable -present...: Pride's frame is right in its surface and not shown).
 */
static int
lv_ca_log(void)
{
	static int on = -1;
	if (on < 0) {
		on = lv_bootarg("lv_metal_calog", 0);
	}
	return on;
}

static void
lv_callers(const char *what)
{
	static int said;
	if (!lv_ca_log() || said++ >= 12) {
		return;
	}
	void *bt[12];
	int n = backtrace(bt, 12);
	char line[900];
	int len = 0;
	for (int i = 2; i < n && len < (int)sizeof(line) - 80; i++) {
		Dl_info di;
		if (dladdr(bt[i], &di) != 0 && di.dli_sname != NULL) {
			len += snprintf(line + len, sizeof(line) - (size_t)len, " < %.60s", di.dli_sname);
		} else {
			len += snprintf(line + len, sizeof(line) - (size_t)len, " < %p", bt[i]);
		}
	}
	fprintf(stderr, "LVMetal: %s:%s\n", what, line);
}

static void
lv_ca_log_one(const char *cls, SEL sel, int kind)
{
	Class c = objc_getClass(cls);
	Method m = c != Nil ? class_getInstanceMethod(c, sel) : NULL;
	if (m == NULL) {
		fprintf(stderr, "LVMetal: calog: no -[%s %s]\n", cls, sel_getName(sel));
		return;
	}
	IMP orig = method_getImplementation(m);
	const char *name = sel_getName(sel);
	if (kind == 0) {            /* id f(void) */
		method_setImplementation(m, imp_implementationWithBlock(^id(id me) {
			id r = ((id (*)(id, SEL))orig)(me, sel);
			static int said;
			if (said++ < 12) {
				fprintf(stderr, "LVMetal: calog: -[%s %s] on %p -> %p (%s)\n", cls, name, (__bridge void *)me, (__bridge void *)r,
				    r != nil ? object_getClassName(r) : "nil");
				lv_callers(name);
			}
			return r;
		}));
	} else if (kind == 1) {     /* void f(void) */
		method_setImplementation(m, imp_implementationWithBlock(^void(id me) {
			static int said;
			if (said++ < 12) {
				/* the drawable's surface, and a second later whether the render server holds it */
				id tex = [me respondsToSelector:@selector(texture)] ? [me performSelector:@selector(texture)] : nil;
				IOSurfaceRef sf = [tex respondsToSelector:@selector(iosurface)] ? [(LVTexture *)tex iosurface] : NULL;
				id layer = [me respondsToSelector:@selector(layer)] ? [me performSelector:@selector(layer)] : nil;
				if (layer != nil) {
					CALayer *l = layer;
					fprintf(stderr, "LVMetal: calog: layer %p %s, superlayer %p, hidden %d, opacity %.2f, bounds %.0fx%.0f, "
					    "contents %p, presentsWithTransaction %d, framebufferOnly %d, pixelFormat %lu\n",
					    (__bridge void *)l, object_getClassName(l), (__bridge void *)l.superlayer, l.hidden, l.opacity,
					    l.bounds.size.width, l.bounds.size.height, (__bridge void *)l.contents,
					    (int)[[l valueForKey:@"presentsWithTransaction"] boolValue], (int)[[l valueForKey:@"framebufferOnly"] boolValue],
					    (unsigned long)[[l valueForKey:@"pixelFormat"] unsignedLongValue]);
				}
				fprintf(stderr, "LVMetal: calog: -[%s %s] on %p, IOSurface %u\n", cls, name, (__bridge void *)me,
				    sf != NULL ? IOSurfaceGetID(sf) : 0);
				lv_callers(name);
				if (sf != NULL) {
					dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_global_queue(0, 0), ^{
						IOSurfaceRef s2 = [(LVTexture *)tex iosurface];
						fprintf(stderr, "LVMetal: calog: IOSurface %u a second after the present: use count %d, in use %d, seed %u\n",
						    IOSurfaceGetID(s2), (int)IOSurfaceGetUseCount(s2), (int)IOSurfaceIsInUse(s2), IOSurfaceGetSeed(s2));
					});
				}
			}
			((void (*)(id, SEL))orig)(me, sel);
		}));
	} else if (kind == 3) {     /* void f(id) */
		method_setImplementation(m, imp_implementationWithBlock(^void(id me, id a) {
			fprintf(stderr, "LVMetal: calog: -[%s %s] %p (%s) on %p\n", cls, name, (__bridge void *)a,
			    a != nil ? object_getClassName(a) : "nil", (__bridge void *)me);
			((void (*)(id, SEL, id))orig)(me, sel, a);
		}));
	} else {                    /* void f(double) */
		method_setImplementation(m, imp_implementationWithBlock(^void(id me, double t) {
			static int said;
			if (said++ < 12) {
				fprintf(stderr, "LVMetal: calog: -[%s %s] %f on %p\n", cls, name, t, (__bridge void *)me);
				lv_callers(name);
			}
			((void (*)(id, SEL, double))orig)(me, sel, t);
		}));
	}
}

static void
lv_ca_log_install(void)
{
	static int done;
	if (!lv_ca_log() || done) {
		return;
	}
	done = 1;
	lv_ca_log_one("CAMetalLayer", sel_registerName("nextDrawable"), 0);
	lv_ca_log_one("CAMetalDrawable", sel_registerName("present"), 1);
	lv_ca_log_one("CAMetalDrawable", sel_registerName("presentAtTime:"), 2);
	lv_ca_log_one("CAMetalDrawable", sel_registerName("presentAfterMinimumDuration:"), 2);
	lv_ca_log_one("CAMetalDrawable", sel_registerName("texture"), 0);
	lv_ca_log_one("CALayer", sel_registerName("setContentsChanged"), 1);
	lv_ca_log_one("CAMetalDrawable", sel_registerName("didPresentAtTime:"), 2);
	lv_ca_log_one("CAMetalDrawable", sel_registerName("sharedEvent"), 0);
	lv_ca_log_one("CAMetalLayer", sel_registerName("setDevice:"), 3);
}

/*
 * Boot-arg lv_pbdiag=1 (diagnostic, PosterBoard): why the gallery's snapshotters end before they start (black poster
 * previews; PosterBoard logs "Snapshotter did not start" but not the error): -[PBFPosterSnapshotter _finishWithError:].
 */
static void
lv_pbdiag_install(void)
{
	static int done;
	if (done++ || !lv_bootarg("lv_pbdiag", 0)) {
		return;
	}
	Class c = objc_getClass("PBFPosterSnapshotter");
	SEL sel = sel_registerName("_finishWithError:");
	Method m = c != Nil ? class_getInstanceMethod(c, sel) : NULL;
	if (m == NULL) {
		fprintf(stderr, "LVMetal: pbdiag: no -[PBFPosterSnapshotter _finishWithError:]\n");
		return;
	}
	IMP orig = method_getImplementation(m);
	method_setImplementation(m, imp_implementationWithBlock(^void(id me, NSError *err) {
		static int said;
		if (said++ < 40) {
			NSString *d = err != nil ? [NSString stringWithFormat:@"%@ %ld %@ | %@", err.domain, (long)err.code,
			    err.localizedDescription, err.userInfo] : @"no error";
			fprintf(stderr, "LVMetal: pbdiag: snapshotter %p finished: %s\n", (__bridge void *)me,
			    [[d stringByReplacingOccurrencesOfString:@"\n" withString:@" "] UTF8String]);
		}
		((void (*)(id, SEL, NSError *))orig)(me, sel, err);
	}));
	/* what PosterBoard's CPU sees of the surface a snapshot is made of */
	SEL cs = sel_registerName("createSnapshotUsingIOSurface:snapshotScale:imageEncoder:error:");
	Method cm = class_getClassMethod(c, cs);
	if (cm != NULL) {
		IMP corig = method_getImplementation(cm);
		method_setImplementation(cm, imp_implementationWithBlock(^id(id cls, id surfaceObj, double scale, id enc, NSError **err) {
			IOSurfaceRef sf = (__bridge IOSurfaceRef)surfaceObj;
			static int said;
			if (sf != NULL && said++ < 40) {
				unsigned colour = 0, opaque = 0;
				uint32_t first = 0;
				size_t w = IOSurfaceGetWidth(sf), h = IOSurfaceGetHeight(sf), rb = IOSurfaceGetBytesPerRow(sf);
				uint32_t seedBefore = IOSurfaceGetSeed(sf);
				if (IOSurfaceLock(sf, kIOSurfaceLockReadOnly, NULL) == 0) {
					const uint8_t *mem = IOSurfaceGetBaseAddress(sf);
					for (int k = 0; k < 64 && mem != NULL && IOSurfaceGetBytesPerElement(sf) == 4; k++) {
						uint32_t px;
						memcpy(&px, mem + (h * (2 * (k / 8) + 1) / 16) * rb + (w * (2 * (k % 8) + 1) / 16) * 4, 4);
						colour += (px & 0xffffff) != 0;
						opaque += (px >> 24) != 0;
						first = first != 0 ? first : px;
					}
					IOSurfaceUnlock(sf, kIOSurfaceLockReadOnly, NULL);
				}
				fprintf(stderr, "LVMetal: pbdiag: snapshot of IOSurface %u (%zux%zu '%.4s', seed %u, class %s): %u of 64 with colour, "
				    "%u opaque (%08x), scale %.2f\n", IOSurfaceGetID(sf), w, h,
				    (const char *)&(uint32_t){ __builtin_bswap32(IOSurfaceGetPixelFormat(sf)) }, seedBefore,
				    object_getClassName(surfaceObj), colour, opaque, first, scale);
			}
			return ((id (*)(id, SEL, id, double, id, NSError **))corig)(cls, cs, surfaceObj, scale, enc, err);
		}));
	}
	fprintf(stderr, "LVMetal: pbdiag on (%s)\n", cm != NULL ? "with the snapshot surfaces" : "-");
}

/*
 * Boot-arg lv_pbdiag=2 (diagnostic, any process with PaperBoardUI - SpringBoard, also without a Metal device): where
 * the switcher's wallpaper overlay gets its flat (0.7 0.3 0.7) picture - the poster scene's snapshot, the effect made
 * of it, the picture a fake blur view is given, the snapshot's file.
 */
static void
lv_paper_describe(const char *what, id img)
{
	static int said;
	if (said++ > 150) {
		return;
	}
	if (img == nil) {
		fprintf(stderr, "LVMetal: paper: %s: nil\n", what);
		return;
	}
	if (![img respondsToSelector:sel_registerName("CGImage")]) {
		fprintf(stderr, "LVMetal: paper: %s: a %s\n", what, object_getClassName(img));
		return;
	}
	CGImageRef cg = ((CGImageRef (*)(id, SEL))objc_msgSend)(img, sel_registerName("CGImage"));
	IOSurfaceRef sf = [img respondsToSelector:sel_registerName("ioSurface")] ?
	    (__bridge IOSurfaceRef)((id (*)(id, SEL))objc_msgSend)(img, sel_registerName("ioSurface")) : NULL;
	uint8_t px[8 * 8 * 4];
	memset(px, 0, sizeof(px));
	unsigned same = 0;
	if (cg != NULL) {
		CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
		CGContextRef ctx = CGBitmapContextCreate(px, 8, 8, 8, 32, cs, (CGBitmapInfo)kCGImageAlphaPremultipliedLast);
		if (ctx != NULL) {
			CGContextDrawImage(ctx, CGRectMake(0, 0, 8, 8), cg);
			CGContextRelease(ctx);
		}
		CGColorSpaceRelease(cs);
		for (int k = 0; k < 64; k++) {
			same += memcmp(px + k * 4, px + 36 * 4, 4) == 0;
		}
	}
	fprintf(stderr, "LVMetal: paper: %s: %s %zux%zu%s, rgba %02x%02x%02x%02x in the middle, %u of 64 samples the same%s\n", what,
	    object_getClassName(img), cg != NULL ? CGImageGetWidth(cg) : 0, cg != NULL ? CGImageGetHeight(cg) : 0,
	    cg == NULL ? " (no CGImage)" : "", px[36 * 4], px[36 * 4 + 1], px[36 * 4 + 2], px[36 * 4 + 3], same,
	    sf != NULL ? ", on an IOSurface" : "");
}

static Method
lv_paper_method(const char *cls, const char *sel, int classMethod)
{
	Class c = objc_getClass(cls);
	Method m = c == Nil ? NULL : classMethod ? class_getClassMethod(c, sel_registerName(sel)) :
	    class_getInstanceMethod(c, sel_registerName(sel));
	fprintf(stderr, "LVMetal: paper: %c[%s %s] %s\n", classMethod ? '+' : '-', cls, sel, m != NULL ? method_getTypeEncoding(m) : "not there");
	return m;
}

/* the method's result and arguments are of these kinds ('?': any); a hook with other ones would retain what is no object */
static int
lv_paper_is(Method m, const char *want)
{
	if (m == NULL) {
		return 0;
	}
	char t[64];
	method_getReturnType(m, t, sizeof(t));
	if (t[0] != want[0] || method_getNumberOfArguments(m) != strlen(want) - 1) {
		return 0;
	}
	for (unsigned i = 1; want[i] != 0; i++) {
		method_getArgumentType(m, i - 1, t, sizeof(t));
		if (want[i] != '?' && t[0] != want[i]) {
			return 0;
		}
	}
	return 1;
}

/* -(id)sel of cls: its result described */
static void
lv_paper_getter(const char *cls, const char *sel)
{
	Method m = lv_paper_method(cls, sel, 0);
	if (m == NULL || method_getTypeEncoding(m)[0] != '@') {
		/* not a getter of an object (-_snapshot is an action: its "result" retained killed SpringBoard) */
		return;
	}
	IMP orig = method_getImplementation(m);
	SEL s = sel_registerName(sel);
	char *what = NULL;
	asprintf(&what, "-[%s %s]", cls, sel);
	method_setImplementation(m, imp_implementationWithBlock(^id(id me) {
		id r = ((id (*)(id, SEL))orig)(me, s);
		char *w = NULL;
		asprintf(&w, "%s of a %s", what, object_getClassName(me));
		if ([r isKindOfClass:[NSURL class]] || [r isKindOfClass:[NSString class]] || [r isKindOfClass:objc_getClass("UIColor")]) {
			static int said;
			if (said++ < 40) {
				fprintf(stderr, "LVMetal: paper: %s: %s\n", w, [[r description] UTF8String]);
			}
		} else {
			lv_paper_describe(w, r);
		}
		free(w);
		return r;
	}));
}

static void
lv_paper_install(void)
{
	static int done;
	if (done || lv_bootarg("lv_pbdiag", 0) < 2) {
		return;
	}
	if (objc_getClass("PBUIFakeBlurView") == Nil) {
		/* PaperBoardUI not loaded (yet): look again for a while */
		static int tries;
		if (tries++ < 20) {
			dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 500 * NSEC_PER_MSEC), dispatch_get_global_queue(0, 0), ^{
				lv_paper_install();
			});
		}
		return;
	}
	done = 1;
	fprintf(stderr, "LVMetal: paper: PaperBoardUI in %s\n", getprogname());
	Method m = lv_paper_method("UIImage", "pbui_imageFromSceneSnapshot:", 1);
	if (lv_paper_is(m, "@@:@")) {
		IMP orig = method_getImplementation(m);
		SEL s = method_getName(m);
		method_setImplementation(m, imp_implementationWithBlock(^id(id cls, id snapshot) {
			id r = ((id (*)(id, SEL, id))orig)(cls, s, snapshot);
			IOSurfaceRef sf = [snapshot respondsToSelector:sel_registerName("IOSurface")] ?
			    (__bridge IOSurfaceRef)((id (*)(id, SEL))objc_msgSend)(snapshot, sel_registerName("IOSurface")) : NULL;
			uint32_t mid = 0, cc = sf != NULL ? __builtin_bswap32(IOSurfaceGetPixelFormat(sf)) : 0;
			if (sf != NULL && IOSurfaceLock(sf, kIOSurfaceLockReadOnly, NULL) == 0) {
				const uint8_t *mem = IOSurfaceGetBaseAddress(sf);
				if (mem != NULL && IOSurfaceGetBytesPerElement(sf) == 4) {
					memcpy(&mid, mem + (IOSurfaceGetHeight(sf) / 2) * IOSurfaceGetBytesPerRow(sf) + (IOSurfaceGetWidth(sf) / 2) * 4, 4);
				}
				IOSurfaceUnlock(sf, kIOSurfaceLockReadOnly, NULL);
			}
			fprintf(stderr, "LVMetal: paper: scene snapshot %s: IOSurface %u '%.4s' %zux%zu, %08x in the middle\n",
			    object_getClassName(snapshot), sf != NULL ? IOSurfaceGetID(sf) : 0, (const char *)&cc,
			    sf != NULL ? IOSurfaceGetWidth(sf) : 0, sf != NULL ? IOSurfaceGetHeight(sf) : 0, mid);
			lv_paper_describe("the picture of the scene snapshot", r);
			return r;
		}));
	}
	const char *const comp[] = { "PBUIBackdropCompositor", "PBUIMaterialCompositor" };
	for (unsigned i = 0; i < 2; i++) {
		m = lv_paper_method(comp[i], "applyEffect:toImage:", 0);
		if (!lv_paper_is(m, "@@:@@")) {
			continue;
		}
		IMP orig = method_getImplementation(m);
		SEL s = method_getName(m);
		const char *name = comp[i];
		method_setImplementation(m, imp_implementationWithBlock(^id(id me, id effect, id image) {
			long style = [effect respondsToSelector:sel_registerName("style")] ?
			    ((long (*)(id, SEL))objc_msgSend)(effect, sel_registerName("style")) : -1;
			char w[96];
			snprintf(w, sizeof(w), "%s style %ld: in", name, style);
			lv_paper_describe(w, image);
			id r = ((id (*)(id, SEL, id, id))orig)(me, s, effect, image);
			snprintf(w, sizeof(w), "%s style %ld: out", name, style);
			lv_paper_describe(w, r);
			return r;
		}));
	}
	m = lv_paper_method("PBUIFakeBlurView", "_imageForStyle:withSource:overrideTraitCollection:result:", 1);
	if (lv_paper_is(m, "@@:q@??")) {
		IMP orig = method_getImplementation(m);
		SEL s = method_getName(m);
		method_setImplementation(m, imp_implementationWithBlock(^id(id cls, long style, id source, void *traits, void *result) {
			id r = ((id (*)(id, SEL, long, id, void *, void *))orig)(cls, s, style, source, traits, result);
			char w[128];
			snprintf(w, sizeof(w), "fake blur style %ld from a %s", style, source != nil ? object_getClassName(source) : "nil");
			lv_paper_describe(w, r);
			return r;
		}));
	}
	m = lv_paper_method("PBUIPosterVariantViewController", "_performSnapshotOnQueue:completion:", 0);
	if (lv_paper_is(m, "v@:??")) {
		IMP orig = method_getImplementation(m);
		SEL s = method_getName(m);
		method_setImplementation(m, imp_implementationWithBlock(^void(id me, void *queue, void *completion) {
			fprintf(stderr, "LVMetal: paper: %s %p takes a snapshot of its scene\n", object_getClassName(me), (__bridge void *)me);
			((void (*)(id, SEL, void *, void *))orig)(me, s, queue, completion);
		}));
	}
	m = lv_paper_method("PBUIPosterVariantViewController", "needsSnapshot", 0);
	if (lv_paper_is(m, "B@:")) {
		IMP orig = method_getImplementation(m);
		SEL s = method_getName(m);
		method_setImplementation(m, imp_implementationWithBlock(^BOOL(id me) {
			BOOL r = ((BOOL (*)(id, SEL))orig)(me, s);
			static int said;
			if (said++ < 12) {
				fprintf(stderr, "LVMetal: paper: %s %p needsSnapshot -> %d\n", object_getClassName(me), (__bridge void *)me, r);
			}
			return r;
		}));
	}
	lv_paper_getter("PBUIPosterVariantViewController", "_snapshotURL");
	lv_paper_getter("PBUIPosterVariantViewController", "averageColor");
	lv_paper_getter("PBUIWallpaperView", "snapshotImage");
	lv_paper_getter("PBUIWallpaperView", "blurredImage");
	lv_paper_getter("PBUIWallpaperView", "snapshotImageURL");
	lv_paper_getter("PBUIWallpaperView", "blurredImageURL");
	lv_paper_getter("PBUIStaticWallpaperView", "snapshotImage");
	lv_paper_getter("PBUIColorWallpaperView", "snapshotImage");
	lv_paper_getter("PBUICachedSnapshotEffectProvider", "snapshot");
}

@implementation LVMetalDeviceImpl

/* stage 1a: what Metal asks the class before it makes a device */
+ (instancetype)alloc
{
	fprintf(stderr, "LVMetal: +alloc in %s\n", getprogname());
	return [super alloc];
}

+ (BOOL)isSubclassOfClass:(Class)c
{
	BOOL r = [super isSubclassOfClass:c];
	fprintf(stderr, "LVMetal: +isSubclassOfClass:%s -> %d\n", class_getName(c), r);
	return r;
}

+ (BOOL)conformsToProtocol:(Protocol *)p
{
	BOOL r = [super conformsToProtocol:p];
	fprintf(stderr, "LVMetal: +conformsToProtocol:%s -> %d\n", protocol_getName(p), r);
	return r;
}

+ (BOOL)instancesRespondToSelector:(SEL)sel
{
	BOOL r = [super instancesRespondToSelector:sel];
	fprintf(stderr, "LVMetal: +instancesRespondToSelector:%s -> %d\n", sel_getName(sel), r);
	return r;
}

+ (BOOL)respondsToSelector:(SEL)sel
{
	BOOL r = [super respondsToSelector:sel];
	fprintf(stderr, "LVMetal: +respondsToSelector:%s -> %d\n", sel_getName(sel), r);
	return r;
}

+ (BOOL)resolveClassMethod:(SEL)sel
{
	fprintf(stderr, "LVMetal: +%s (class method, not there)\n", sel_getName(sel));
	return [super resolveClassMethod:sel];
}

- (instancetype)lv_initCommon:(const char *)how port:(unsigned)port
{
	fprintf(stderr, "LVMetal: %s (port %u) in %s\n", how, port, getprogname());
	if (!lv_metal_allowed()) {
		return nil;
	}
	/*
	 * _MTLDevice's own init (its library builder and other state): [super init] here would be NSObject's (the
	 * method is compiled into LVMetalDeviceImpl) and newDefaultLibraryWithBundle: crashed on a NULL builder (mt7).
	 */
	Class base = objc_getClass("_MTLDevice");
	if (base != Nil && [self isKindOfClass:base]) {
		struct objc_super sup = { .receiver = self, .super_class = base };
		id r = ((id (*)(struct objc_super *, SEL))objc_msgSendSuper)(&sup, @selector(init));
		fprintf(stderr, "LVMetal: _MTLDevice init -> %p\n", (__bridge void *)r);
		return r;
	}
	return [super init];
}

- (instancetype)initWithAcceleratorPort:(unsigned)port
{
	return [self lv_initCommon:"-initWithAcceleratorPort:" port:port];
}

- (instancetype)initWithAcceleratorPort:(unsigned)port options:(unsigned long long)options
{
	return [self lv_initCommon:"-initWithAcceleratorPort:options:" port:port];
}

- (instancetype)initWithAcceleratorPort:(unsigned)port simultaneousInstances:(unsigned long long)n
{
	return [self lv_initCommon:"-initWithAcceleratorPort:simultaneousInstances:" port:port];
}

- (NSString *)name
{
	return @"Adreno 512 (lavender)";
}

/* what an A11 (Apple4) answers: CAMetalLayer threw "unsupported extended range format" without it (run mt6) */
- (BOOL)supportsFamily:(MTLGPUFamily)family
{
	BOOL r = (family >= MTLGPUFamilyApple1 && family <= MTLGPUFamilyApple4) || family == MTLGPUFamilyCommon1 ||
	    family == MTLGPUFamilyCommon2;
	fprintf(stderr, "LVMetal: -supportsFamily:%ld -> %d\n", (long)family, r);
	return r;
}

- (BOOL)supportsFeatureSet:(MTLFeatureSet)set
{
	BOOL r = set <= 15;     /* iOS GPU families 1-4, v1-v5 (MTLFeatureSet_iOS_GPUFamily1_v1 .. GPUFamily4_v2) */
	fprintf(stderr, "LVMetal: -supportsFeatureSet:%lu -> %d\n", (unsigned long)set, r);
	return r;
}

- (BOOL)supportsTextureSampleCount:(NSUInteger)n
{
	return n == 1 || n == 4;
}

- (MTLSize)maxThreadsPerThreadgroup
{
	NSUInteger m = (NSUInteger)lv_bootarg("lv_metal_maxthreads", 128);   /* (512-thread groups hung the GPU, run prdl) */
	return MTLSizeMake(m, m, 64);
}

/*
 * Limits (A11-class values where the Adreno 512 allows them). _MTLDevice's own answer is 0: MetalKit's mesh buffers
 * check length - 1 < maxBufferLength and gave nil, which ModelIO put into an array (PridePoster, run prd6).
 */
- (NSUInteger)maxBufferLength { return 256u << 20; }
- (NSUInteger)maxThreadgroupMemoryLength { return 16384; }
- (uint64_t)recommendedMaxWorkingSetSize { return 1024ull << 20; }
- (NSUInteger)currentAllocatedSize { return 0; }
- (NSUInteger)maxArgumentBufferSamplerCount { return 16; }
- (NSUInteger)maxTransferRate { return 0; }
- (BOOL)areProgrammableSamplePositionsSupported { return NO; }
- (BOOL)areRasterOrderGroupsSupported { return NO; }
- (BOOL)isDepth24Stencil8PixelFormatSupported { return YES; }
- (BOOL)supports32BitFloatFiltering { return YES; }
- (BOOL)supports32BitMSAA { return NO; }
- (BOOL)supportsBCTextureCompression { return NO; }
- (BOOL)supportsQueryTextureLOD { return YES; }
- (BOOL)supportsShaderBarycentricCoordinates { return NO; }
- (MTLReadWriteTextureTier)readWriteTextureSupport { return MTLReadWriteTextureTierNone; }
- (MTLArgumentBuffersTier)argumentBuffersSupport { return MTLArgumentBuffersTier1; }
- (NSUInteger)sparseTileSizeInBytes { return 0; }

- (uint64_t)registryID
{
	return 0x4c56;
}

- (BOOL)isLowPower
{
	return NO;
}

- (BOOL)isHeadless
{
	return NO;
}

- (BOOL)isRemovable
{
	return NO;
}

- (BOOL)hasUnifiedMemory
{
	return YES;
}

- (BOOL)respondsToSelector:(SEL)sel
{
	/*
	 * _MTLDevice has -targetDeviceInfo, but only a real driver fills it: MTLPipelineLibraryBuilder::newLibraryWithFile
	 * asks for it when the device answers and read NULL + 0x10 (SpringBoard's Siri orb, -[SUICOrbView
	 * _loadMetalPipelines], run asc); without it Metal takes its own path.
	 */
	BOOL r = sel != sel_registerName("targetDeviceInfo") && [super respondsToSelector:sel];
	fprintf(stderr, "LVMetal: -respondsToSelector:%s -> %d\n", sel_getName(sel), r);
	return r;
}

/* ---- stage 1b: the objects (LVMetalObjects.m) ---- */
- (id<MTLCommandQueue>)newCommandQueue
{
	return [[LVCommandQueue alloc] initWithDevice:(id<MTLDevice>)self];
}

- (id<MTLCommandQueue>)newCommandQueueWithMaxCommandBufferCount:(NSUInteger)n
{
	(void)n;
	return [self newCommandQueue];
}

- (id<MTLBuffer>)newBufferWithLength:(NSUInteger)length options:(MTLResourceOptions)options
{
	return [[LVBuffer alloc] initWithDevice:(id<MTLDevice>)self length:length options:options bytes:NULL];
}

- (id<MTLBuffer>)newBufferWithBytes:(const void *)bytes length:(NSUInteger)length options:(MTLResourceOptions)options
{
	return [[LVBuffer alloc] initWithDevice:(id<MTLDevice>)self length:length options:options bytes:bytes];
}

- (id<MTLBuffer>)newBufferWithBytesNoCopy:(void *)p length:(NSUInteger)length options:(MTLResourceOptions)options
                              deallocator:(void (^)(void *, NSUInteger))dealloc
{
	(void)dealloc;
	/* (a copy for now: the caller's memory stays the caller's) */
	return [[LVBuffer alloc] initWithDevice:(id<MTLDevice>)self length:length options:options bytes:p];
}

- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)d
{
	LVTexture *t = [[LVTexture alloc] initWithDevice:(id<MTLDevice>)self descriptor:d iosurface:NULL plane:0];
	if (d.width >= 1000 && d.height >= 1000) {
		fprintf(stderr, "LVMetal: big texture %p %lux%lu fmt %lu usage %lu storage %lu\n", (__bridge void *)t,
		    (unsigned long)d.width, (unsigned long)d.height, (unsigned long)d.pixelFormat, (unsigned long)d.usage,
		    (unsigned long)d.storageMode);
	}
	return t;
}

- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)d iosurface:(IOSurfaceRef)surface plane:(NSUInteger)plane
{
	LVTexture *t = [[LVTexture alloc] initWithDevice:(id<MTLDevice>)self descriptor:d iosurface:surface plane:plane];
	lv_ca_log_install();
	lv_callers("texture on an IOSurface");
	fprintf(stderr, "LVMetal: texture %p on IOSurface %u (%lux%lu fmt %lu usage %lu)\n", (__bridge void *)t,
	    IOSurfaceGetID(surface), (unsigned long)d.width, (unsigned long)d.height, (unsigned long)d.pixelFormat,
	    (unsigned long)d.usage);
	return t;
}

/* Metal SPI, asked by ImageIO for ATX files with pre-twiddled ASTC (LVTextureLayout) */
- (id)newTextureLayoutWithDescriptor:(MTLTextureDescriptor *)d isHeapOrBufferBacked:(BOOL)backed
{
	(void)backed;
	static int said;
	if (said++ < 4) {
		fprintf(stderr, "LVMetal: texture layout %lux%lu fmt %lu in %s\n", (unsigned long)d.width, (unsigned long)d.height,
		    (unsigned long)d.pixelFormat, getprogname());
	}
	return [[LVTextureLayout alloc] initWithDescriptor:d];
}

- (id<MTLSamplerState>)newSamplerStateWithDescriptor:(MTLSamplerDescriptor *)d
{
	return [[LVSampler alloc] initWithDevice:(id<MTLDevice>)self descriptor:d];
}

- (id<MTLDepthStencilState>)newDepthStencilStateWithDescriptor:(MTLDepthStencilDescriptor *)d
{
	return [[LVDepthState alloc] initWithDevice:(id<MTLDevice>)self descriptor:d];
}

- (id<MTLRenderPipelineState>)newRenderPipelineStateWithDescriptor:(MTLRenderPipelineDescriptor *)d error:(NSError **)error
{
	if (error != NULL) {
		*error = nil;
	}
	/* stage 3: shaders from the cache (LVMetalGPU.m); without them the pipeline draws nothing */
	return [[LVPipeline alloc] initWithDevice:(id<MTLDevice>)self descriptor:d];
}

- (id<MTLRenderPipelineState>)newRenderPipelineStateWithDescriptor:(MTLRenderPipelineDescriptor *)d options:(MTLPipelineOption)o
                                                        reflection:(MTLAutoreleasedRenderPipelineReflection *)r error:(NSError **)error
{
	(void)o;
	if (r != NULL) {
		*r = nil;
	}
	return [self newRenderPipelineStateWithDescriptor:d error:error];
}

- (id<MTLComputePipelineState>)newComputePipelineStateWithFunction:(id<MTLFunction>)f error:(NSError **)error
{
	if (error != NULL) {
		*error = nil;
	}
	/* stage 3: kernels from the cache (LVComputePipeline) */
	return [[LVComputePipeline alloc] initWithDevice:(id<MTLDevice>)self function:f];
}

- (id<MTLComputePipelineState>)newComputePipelineStateWithFunction:(id<MTLFunction>)f options:(MTLPipelineOption)o
                                                         reflection:(MTLAutoreleasedComputePipelineReflection *)r error:(NSError **)error
{
	(void)o;
	if (r != NULL) {
		*r = nil;
	}
	return [self newComputePipelineStateWithFunction:f error:error];
}

- (id<MTLComputePipelineState>)newComputePipelineStateWithDescriptor:(MTLComputePipelineDescriptor *)d options:(MTLPipelineOption)o
                                                           reflection:(MTLAutoreleasedComputePipelineReflection *)r error:(NSError **)error
{
	(void)o;
	if (r != NULL) {
		*r = nil;
	}
	return [self newComputePipelineStateWithFunction:d.computeFunction error:error];
}

- (void)newComputePipelineStateWithFunction:(id<MTLFunction>)f completionHandler:(MTLNewComputePipelineStateCompletionHandler)done
{
	done([self newComputePipelineStateWithFunction:f error:NULL], nil);
}

- (NSUInteger)minimumLinearTextureAlignmentForPixelFormat:(MTLPixelFormat)f
{
	(void)f;
	return 64;
}

- (NSUInteger)minimumTextureBufferAlignmentForPixelFormat:(MTLPixelFormat)f
{
	(void)f;
	return 64;
}

- (NSString *)description
{
	return @"<LVMetalDevice: Adreno 512>";
}

/* everything else: written down, answered with nil / 0 */
- (NSMethodSignature *)methodSignatureForSelector:(SEL)sel
{
	NSMethodSignature *s = [super methodSignatureForSelector:sel];
	if (s != nil) {
		return s;
	}
	fprintf(stderr, "LVMetal: -%s (not there: nil)\n", sel_getName(sel));
	return [NSMethodSignature signatureWithObjCTypes:"@@:"];
}

- (void)forwardInvocation:(NSInvocation *)inv
{
	id none = nil;
	[inv setReturnValue:&none];
}

@end

/*
 * Metal takes a driver class only if it is a subclass of its private _MTLDevice. That class is not in the SDK,
 * so the class Metal is named (LVMetalDevice) is made at load time with _MTLDevice as its superclass, carrying
 * the methods of LVMetalDeviceImpl above. (Calls to super in them reach NSObject's, not _MTLDevice's.)
 */
__attribute__((constructor)) static void
lv_metal_make_class(void)
{
	/*
	 * Only in an allowed process. Elsewhere there is no LVMetalDevice: Metal finds the bundle's NSObject class,
	 * passes the plugin over and the process stays on GL. (An init that answers nil is no way out: QuartzCore
	 * asked again and again and backboardd stopped drawing, run mt4.)
	 */
	lv_paper_install();
	if (!lv_metal_allowed()) {
		return;
	}
	Class base = objc_getClass("_MTLDevice"), impl = objc_getClass("LVMetalDeviceImpl");
	if (base == Nil || impl == Nil || objc_getClass("LVMetalDevice") != Nil) {
		fprintf(stderr, "LVMetal: no _MTLDevice (%p) or impl (%p) - no class\n", (__bridge void *)base, (__bridge void *)impl);
		return;
	}
	Class c = objc_allocateClassPair(base, "LVMetalDevice", 0);
	if (c == Nil) {
		return;
	}
	unsigned n = 0;
	Method *m = class_copyMethodList(impl, &n);
	for (unsigned i = 0; i < n; i++) {
		class_addMethod(c, method_getName(m[i]), method_getImplementation(m[i]), method_getTypeEncoding(m[i]));
	}
	free(m);
	m = class_copyMethodList(object_getClass(impl), &n);
	for (unsigned i = 0; i < n; i++) {
		class_addMethod(object_getClass(c), method_getName(m[i]), method_getImplementation(m[i]), method_getTypeEncoding(m[i]));
	}
	free(m);
	class_addProtocol(c, @protocol(MTLDevice));
	/* Metal's MTLAddDevice asserts [newDevice conformsToProtocol:@protocol(MTLDeviceSPI)] (run mt5) */
	const char *const spi[] = { "MTLDeviceSPI", "MTLDeviceSPIDebugging" };
	for (unsigned i = 0; i < sizeof(spi) / sizeof(spi[0]); i++) {
		Protocol *p = objc_getProtocol(spi[i]);
		if (p != NULL) {
			class_addProtocol(c, p);
		}
		fprintf(stderr, "LVMetal: protocol %s %s\n", spi[i], p != NULL ? "added" : "not found");
	}
	objc_registerClassPair(c);
	fprintf(stderr, "LVMetal: class LVMetalDevice made under _MTLDevice in %s\n", getprogname());
	/* stage 3: remember the function constants' values (specialization of the shaders, LVMetalGPU.m) */
	lv_metal_hooks();
	lv_spec_hooks();
	lv_pbdiag_install();
	lv_exception_handler();
}
