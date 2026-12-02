/*
 * lavender: METAL-PLAN stage 1 - the Metal driver bundle (/System/Library/Extensions/LVMetal.bundle).
 *
 * The kernel names it on the IOAcceleratorES service (xnu 1226: boot-args lv_metal_plugin=LVMetal,
 * lv_metal_class=LVMetalDevice). Metal then loads this bundle and makes an LVMetalDevice. A device is given only
 * to the processes in boot-arg lv_metal_procs (comma list, default AegirPoster); everywhere else the init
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
	strlcpy(lv_procs, "AegirPoster", sizeof(lv_procs));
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
		if (strcmp(t, me) == 0 || strcmp(t, "*") == 0) {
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
 * Showing a presented drawable. -[CAMetalDrawable present] puts the drawable's IOSurface into the layer's image queue
 * (CAImageQueueInsertImage succeeds), but the render server (backboardd, CoreAnimation over our GL) never takes an
 * image from that queue: it never attaches the surface, and a second later QuartzCore gives the drawable up
 * (-didPresentAtTime: 0) - Pride's poster stayed the gradient under its Metal layer (runs prej-prel). What the render
 * server does show is a layer whose contents is an IOSurface. So after the present, a sublayer of the CAMetalLayer
 * ("lv-frame", the layer's size, on top) gets the drawable's surface as its contents, in a transaction of its own
 * on the main thread. The drawables take turns among a few surfaces: each frame is a contents change.
 * Boot-arg lv_metal_show=0: not done.
 */
static int
lv_show_on(void)
{
	static int on = -1;
	if (on < 0) {
		on = lv_bootarg("lv_metal_show", 1);
	}
	return on;
}

static void
lv_show(id drawable)
{
	id tex = [drawable respondsToSelector:@selector(texture)] ? [drawable performSelector:@selector(texture)] : nil;
	CALayer *layer = [drawable respondsToSelector:@selector(layer)] ? [drawable performSelector:@selector(layer)] : nil;
	IOSurfaceRef sf = [tex respondsToSelector:@selector(iosurface)] ? [(LVTexture *)tex iosurface] : NULL;
	if (layer == nil || sf == NULL) {
		return;
	}
	CFRetain(sf);
	void (^put)(void) = ^{
		[(id)NSClassFromString(@"CATransaction") begin];
		[(id)NSClassFromString(@"CATransaction") setDisableActions:YES];
		CALayer *top = nil;
		for (CALayer *l in layer.sublayers) {
			if ([l.name isEqualToString:@"lv-frame"]) {
				top = l;
			}
		}
		if (top == nil) {
			top = [(id)NSClassFromString(@"CALayer") layer];
			top.name = @"lv-frame";
			top.zPosition = 1e6;
			[layer addSublayer:top];
			fprintf(stderr, "LVMetal: show: frames of CAMetalLayer %p go to its sublayer %p\n", (__bridge void *)layer,
			    (__bridge void *)top);
		}
		top.frame = layer.bounds;
		top.contentsScale = layer.contentsScale;
		top.contentsGravity = @"resize";
		top.opaque = layer.opaque;
		top.contents = (__bridge id)sf;
		[(id)NSClassFromString(@"CATransaction") commit];
		CFRelease(sf);
	};
	if ([NSThread isMainThread]) {
		put();
	} else {
		dispatch_async(dispatch_get_main_queue(), put);
	}
}

static void
lv_show_hook(const char *selname, int kind)
{
	Class c = objc_getClass("CAMetalDrawable");
	SEL sel = sel_registerName(selname);
	Method m = c != Nil ? class_getInstanceMethod(c, sel) : NULL;
	if (m == NULL) {
		fprintf(stderr, "LVMetal: show: no -[CAMetalDrawable %s]\n", selname);
		return;
	}
	IMP orig = method_getImplementation(m);
	if (kind == 0) {
		method_setImplementation(m, imp_implementationWithBlock(^void(id me) {
			((void (*)(id, SEL))orig)(me, sel);
			lv_show(me);
		}));
	} else {
		method_setImplementation(m, imp_implementationWithBlock(^void(id me, double t) {
			((void (*)(id, SEL, double))orig)(me, sel, t);
			lv_show(me);
		}));
	}
}

static void
lv_show_install(void)
{
	static int done;
	if (done || !lv_show_on()) {
		return;
	}
	done = 1;
	lv_show_hook("present", 0);
	lv_show_hook("presentAtTime:", 1);
	lv_show_hook("presentAfterMinimumDuration:", 1);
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
	BOOL r = [super respondsToSelector:sel];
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
	lv_show_install();
	lv_ca_log_install();
	lv_callers("texture on an IOSurface");
	fprintf(stderr, "LVMetal: texture %p on IOSurface %u (%lux%lu fmt %lu usage %lu)\n", (__bridge void *)t,
	    IOSurfaceGetID(surface), (unsigned long)d.width, (unsigned long)d.height, (unsigned long)d.pixelFormat,
	    (unsigned long)d.usage);
	return t;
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
	lv_exception_handler();
}
