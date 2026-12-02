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
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <sys/sysctl.h>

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

@interface LVMetalDevice : NSObject <MTLDevice>
@end

@implementation LVMetalDevice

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
