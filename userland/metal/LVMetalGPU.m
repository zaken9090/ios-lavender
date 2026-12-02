/*
 * lavender: METAL-PLAN stage 3 - LVMetal's GPU path.
 *
 * lvmtl (userland/metal/lvmtl.c, built into /usr/lib/libOSMesa.8.dylib) is found with dlopen/dlsym: without it, or
 * with boot-arg lv_metal_gpu=0, LVMetal stays on the CPU path of stage 1 (clears only). Shaders come from the cache
 * /System/Library/Extensions/LVMetal.bundle/shaders.lvmc (tools/metalcache.py on the host, installed by the kernel,
 * xnu 1228): per Metal function where its buffers, textures and samplers go, its NIR built with the constants'
 * defaults, and the library's SPIR-V. A function made with constant values (MTLFunctionConstantValues, recorded by
 * the hooks below) is compiled here from the SPIR-V with those values as specialization constants (Iridium: the
 * constant with Metal index N is SpecId 3 + N, its "defined" flag SpecId 3 + 65536 + N).
 */
#import "LVMetalGPU.h"
#import <objc/runtime.h>
#import <objc/message.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <unistd.h>

int
lv_bootarg(const char *name, int def)
{
	char args[1024] = "", key[64];
	size_t len = sizeof(args) - 1;
	if (sysctlbyname("kern.bootargs", args, &len, NULL, 0) != 0) {
		return def;
	}
	args[len] = 0;
	snprintf(key, sizeof(key), "%s=", name);
	for (const char *p = args; (p = strstr(p, key)) != NULL; p++) {
		if (p == args || p[-1] == ' ') {
			return atoi(p + strlen(key));
		}
	}
	return def;
}

static struct lvmtl_api api;
static const struct lvmc_rec *recs;
static uint32_t nrecs, nlibs;
static const uint8_t *cache;
static size_t cache_size;
static uint32_t lib_off[16], lib_size[16];

static void
lv_load_cache(void)
{
	const char *path = "/System/Library/Extensions/LVMetal.bundle/shaders.lvmc";
	int fd = open(path, O_RDONLY);
	struct stat st;
	if (fd < 0 || fstat(fd, &st) != 0 || st.st_size < 16 + 128) {
		fprintf(stderr, "LVMetal: no shader cache (%s)\n", path);
		if (fd >= 0) {
			close(fd);
		}
		return;
	}
	void *m = mmap(NULL, (size_t)st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
	close(fd);
	if (m == MAP_FAILED || memcmp(m, "LVMC0002", 8) != 0) {
		fprintf(stderr, "LVMetal: shader cache unreadable (want LVMC0002)\n");
		return;
	}
	cache = m;
	cache_size = (size_t)st.st_size;
	memcpy(&nrecs, cache + 8, 4);
	memcpy(&nlibs, cache + 12, 4);
	if (nlibs > 16 || 16 + 128 + (size_t)nrecs * sizeof(struct lvmc_rec) > cache_size) {
		nrecs = nlibs = 0;
		return;
	}
	for (uint32_t i = 0; i < nlibs; i++) {
		memcpy(&lib_off[i], cache + 16 + 8 * i, 4);
		memcpy(&lib_size[i], cache + 20 + 8 * i, 4);
		if ((size_t)lib_off[i] + lib_size[i] > cache_size) {
			lib_size[i] = 0;
		}
	}
	recs = (const struct lvmc_rec *)(cache + 16 + 128);
	fprintf(stderr, "LVMetal: shader cache: %u functions, %u libraries\n", nrecs, nlibs);
}

const struct lvmtl_api *
lv_gpu(void)
{
	static dispatch_once_t once;
	static int ok;
	dispatch_once(&once, ^{
		if (!lv_bootarg("lv_metal_gpu", 1)) {
			fprintf(stderr, "LVMetal: GPU path off (lv_metal_gpu=0)\n");
			return;
		}
		void *h = dlopen("/usr/lib/libOSMesa.8.dylib", RTLD_NOW | RTLD_LOCAL);
		if (h == NULL) {
			fprintf(stderr, "LVMetal: no libOSMesa: %s\n", dlerror());
			return;
		}
#define SYM(f) api.f = dlsym(h, "lvmtl_" #f)
		SYM(init); SYM(shader_create); SYM(shader_spirv); SYM(sampler_create); SYM(blend_create); SYM(depth_create);
		SYM(state_destroy); SYM(buffer_create); SYM(texture_create); SYM(texture_iosurface); SYM(texture_upload);
		SYM(res_destroy); SYM(pass_begin); SYM(draw); SYM(pass_end); SYM(flush);
#undef SYM
		if (api.init == NULL || api.flush == NULL || api.draw == NULL || api.shader_spirv == NULL) {
			fprintf(stderr, "LVMetal: libOSMesa has no lvmtl entry points\n");
			return;
		}
		ok = api.init();
		fprintf(stderr, "LVMetal: GPU path %s\n", ok ? "on" : "not available (lvmtl_init failed)");
		if (ok) {
			lv_load_cache();
		}
	});
	return ok ? &api : NULL;
}

const struct lvmc_rec *
lv_shader_rec(NSString *name, unsigned stage)
{
	const char *n = name.UTF8String;
	if (n == NULL || lv_gpu() == NULL) {
		return NULL;
	}
	for (uint32_t i = 0; i < nrecs; i++) {
		if (recs[i].stage == stage && strncmp(recs[i].name, n, sizeof(recs[i].name)) == 0) {
			if ((size_t)recs[i].nir_off + recs[i].nir_size > cache_size) {
				return NULL;
			}
			return &recs[i];
		}
	}
	return NULL;
}

void *
lv_shader(const struct lvmc_rec *rec, NSData *specs)
{
	static NSMutableDictionary *made;
	static NSLock *lock;
	static dispatch_once_t once;
	dispatch_once(&once, ^{
		lock = [NSLock new];
		made = [NSMutableDictionary dictionary];
	});
	uint32_t i = (uint32_t)(rec - recs);
	NSMutableData *key = [NSMutableData dataWithBytes:&i length:4];
	if (specs != nil) {
		[key appendData:specs];
	}
	[lock lock];
	NSValue *v = made[key];
	void *s = v.pointerValue;
	if (v == nil) {
		CFAbsoluteTime t0 = CFAbsoluteTimeGetCurrent();
		unsigned n = (unsigned)(specs.length / sizeof(struct lvmtl_spec));
		if (n == 0) {
			s = api.shader_create(rec->stage == 1, cache + rec->nir_off, rec->nir_size);
		} else if (rec->lib < nlibs && lib_size[rec->lib] != 0) {
			char name[65];
			memcpy(name, rec->name, 64);
			name[64] = 0;
			s = api.shader_spirv(rec->stage == 1, (const uint32_t *)(cache + lib_off[rec->lib]), lib_size[rec->lib] / 4, name,
			    specs.bytes, n);
		}
		made[key] = [NSValue valueWithPointer:s];
		fprintf(stderr, "LVMetal: shader %s (%u constants) -> %p (%.1f ms)\n", rec->name, n / 2, s,
		    (CFAbsoluteTimeGetCurrent() - t0) * 1e3);
	}
	[lock unlock];
	return s;
}

/* ---- function constants: what the app set, kept on the MTLFunctionConstantValues and then on the function ---- */
static char kVals;

static unsigned
lv_type_size(MTLDataType t)
{
	switch (t) {
	case MTLDataTypeBool: case MTLDataTypeChar: case MTLDataTypeUChar:
		return 1;
	case MTLDataTypeHalf: case MTLDataTypeShort: case MTLDataTypeUShort:
		return 2;
	case MTLDataTypeFloat: case MTLDataTypeInt: case MTLDataTypeUInt:
		return 4;
	case MTLDataTypeLong: case MTLDataTypeULong:
		return 8;
	default:
		return 0;
	}
}

static void
lv_record_value(id cv, id key, const void *value, MTLDataType type)
{
	unsigned sz = lv_type_size(type);
	if (cv == nil || key == nil || value == NULL) {
		return;
	}
	if (sz == 0) {
		fprintf(stderr, "LVMetal: function constant %s of type %lu not taken\n", [[key description] UTF8String],
		    (unsigned long)type);
		return;
	}
	uint64_t bits = 0;
	memcpy(&bits, value, sz);
	if (type == MTLDataTypeBool) {
		bits = bits != 0;
	}
	@synchronized (cv) {
		NSMutableDictionary *d = objc_getAssociatedObject(cv, &kVals);
		if (d == nil) {
			d = [NSMutableDictionary dictionary];
			objc_setAssociatedObject(cv, &kVals, d, OBJC_ASSOCIATION_RETAIN);
		}
		d[key] = [NSData dataWithBytes:&bits length:8];
	}
}

/* hooked selectors: 0-3 the library's specializing calls, 4-6 the constant-value setters; per class that has them
 * (Metal's image: MTLFunctionConstantValues and its MTLFunctionConstantValuesInternal, _MTLLibrary ...) */
#define LV_MAXHOOK 8
#define LV_KINDS 7
static struct { __unsafe_unretained Class c; IMP orig; } hk[LV_KINDS][LV_MAXHOOK];
static unsigned nhk[LV_KINDS];

/*
 * The original of a hooked method. A subclass's original may call super, which lands in the superclass's hook: the
 * search then starts above the class already used (per thread), so the chain runs once (no loop). LV_CALL wraps
 * the call and puts the cursor back.
 */
static __thread __unsafe_unretained Class lv_cur[LV_KINDS];

static IMP
lv_orig(int kind, id self)
{
	Class start = lv_cur[kind] != Nil ? class_getSuperclass(lv_cur[kind]) : object_getClass(self);
	for (Class c = start; c != Nil; c = class_getSuperclass(c)) {
		for (unsigned i = 0; i < nhk[kind]; i++) {
			if (hk[kind][i].c == c) {
				lv_cur[kind] = c;
				return hk[kind][i].orig;
			}
		}
	}
	return NULL;
}

#define LV_CALL(kind, expr) do { __unsafe_unretained Class lv_saved = lv_cur[kind]; expr; lv_cur[kind] = lv_saved; } while (0)

static void
h_setIdx(id self, SEL _cmd, const void *value, MTLDataType type, NSUInteger index)
{
	lv_record_value(self, @(index), value, type);
	LV_CALL(4, ((void (*)(id, SEL, const void *, MTLDataType, NSUInteger))lv_orig(4, self))(self, _cmd, value, type, index));
}

static void
h_setRange(id self, SEL _cmd, const void *values, MTLDataType type, NSRange range)
{
	unsigned sz = lv_type_size(type);
	for (NSUInteger i = 0; i < range.length && sz != 0; i++) {
		lv_record_value(self, @(range.location + i), (const uint8_t *)values + i * sz, type);
	}
	LV_CALL(5, ((void (*)(id, SEL, const void *, MTLDataType, NSRange))lv_orig(5, self))(self, _cmd, values, type, range));
}

static void
h_setName(id self, SEL _cmd, const void *value, MTLDataType type, NSString *name)
{
	lv_record_value(self, [name copy], value, type);
	LV_CALL(6, ((void (*)(id, SEL, const void *, MTLDataType, NSString *))lv_orig(6, self))(self, _cmd, value, type, name));
}

static void
lv_attach(id f, id cv)
{
	if (f == nil || cv == nil) {
		return;
	}
	NSDictionary *d;
	@synchronized (cv) {
		d = [objc_getAssociatedObject(cv, &kVals) copy];
	}
	if (d != nil) {
		objc_setAssociatedObject(f, &kVals, d, OBJC_ASSOCIATION_RETAIN);
	}
}

/* the library's specializing calls */

typedef id __attribute__((ns_returns_retained)) (*lv_newfn_t)(id, SEL, id, id, NSError *__autoreleasing *);
typedef id __attribute__((ns_returns_retained)) (*lv_newdesc_t)(id, SEL, id, NSError *__autoreleasing *);

static id __attribute__((ns_returns_retained))
h_newFn(id self, SEL _cmd, NSString *name, id cv, NSError *__autoreleasing *err)
{
	id f;
	LV_CALL(0, f = ((lv_newfn_t)lv_orig(0, self))(self, _cmd, name, cv, err));
	lv_attach(f, cv);
	return f;
}

static void
h_newFnAsync(id self, SEL _cmd, NSString *name, id cv, void (^done)(id, NSError *))
{
	void (^wrap)(id, NSError *) = ^(id f, NSError *e) {
		lv_attach(f, cv);
		if (done != nil) {
			done(f, e);
		}
	};
	LV_CALL(1, ((void (*)(id, SEL, NSString *, id, id))lv_orig(1, self))(self, _cmd, name, cv, wrap));
}

static id __attribute__((ns_returns_retained))
h_newDesc(id self, SEL _cmd, id desc, NSError *__autoreleasing *err)
{
	id f;
	LV_CALL(2, f = ((lv_newdesc_t)lv_orig(2, self))(self, _cmd, desc, err));
	lv_attach(f, [desc respondsToSelector:@selector(constantValues)] ? [desc constantValues] : nil);
	return f;
}

static void
h_newDescAsync(id self, SEL _cmd, id desc, void (^done)(id, NSError *))
{
	id cv = [desc respondsToSelector:@selector(constantValues)] ? [desc constantValues] : nil;
	void (^wrap)(id, NSError *) = ^(id f, NSError *e) {
		lv_attach(f, cv);
		if (done != nil) {
			done(f, e);
		}
	};
	LV_CALL(3, ((void (*)(id, SEL, id, id))lv_orig(3, self))(self, _cmd, desc, wrap));
}

void
lv_metal_hooks(void)
{
	Class cvc = objc_getClass("MTLFunctionConstantValues");
	Dl_info info;
	if (cvc == Nil || dladdr((__bridge const void *)cvc, &info) == 0 || info.dli_fname == NULL) {
		fprintf(stderr, "LVMetal: hooks: no MTLFunctionConstantValues\n");
		return;
	}
	static const char *const sels[LV_KINDS] = { "newFunctionWithName:constantValues:error:",
		"newFunctionWithName:constantValues:completionHandler:", "newFunctionWithDescriptor:error:",
		"newFunctionWithDescriptor:completionHandler:", "setConstantValue:type:atIndex:",
		"setConstantValues:type:withRange:", "setConstantValue:type:withName:" };
	static const IMP imps[LV_KINDS] = { (IMP)h_newFn, (IMP)h_newFnAsync, (IMP)h_newDesc, (IMP)h_newDescAsync,
		(IMP)h_setIdx, (IMP)h_setRange, (IMP)h_setName };
	unsigned nc = 0;
	const char **names = objc_copyClassNamesForImage(info.dli_fname, &nc);
	for (unsigned i = 0; i < nc; i++) {
		Class c = objc_getClass(names[i]);
		unsigned nm = 0;
		Method *ms = c != Nil ? class_copyMethodList(c, &nm) : NULL;
		for (unsigned j = 0; j < nm; j++) {
			const char *s = sel_getName(method_getName(ms[j]));
			for (int k = 0; k < LV_KINDS; k++) {
				if (strcmp(s, sels[k]) == 0 && nhk[k] < LV_MAXHOOK) {
					hk[k][nhk[k]].c = c;
					hk[k][nhk[k]].orig = method_setImplementation(ms[j], imps[k]);
					nhk[k]++;
					fprintf(stderr, "LVMetal: hook %s -%s\n", names[i], s);
				}
			}
		}
		free(ms);
	}
	free(names);
	fprintf(stderr, "LVMetal: hooks: %u/%u/%u setters, %u classes in %s\n", nhk[4], nhk[5], nhk[6], nc, info.dli_fname);
}

NSData *
lv_function_specs(id<MTLFunction> f)
{
	NSDictionary *d = f != nil ? objc_getAssociatedObject(f, &kVals) : nil;
	if (d.count == 0) {
		return nil;
	}
	NSDictionary *fc = [(id)f respondsToSelector:@selector(functionConstantsDictionary)] ? [f functionConstantsDictionary] : nil;
	NSMutableData *out = [NSMutableData data];
	NSArray *keys = [d.allKeys sortedArrayUsingComparator:^NSComparisonResult(id a, id b) {
		return [[a description] compare:[b description]];
	}];
	for (id k in keys) {
		NSUInteger index;
		if ([k isKindOfClass:[NSNumber class]]) {
			index = [k unsignedIntegerValue];
		} else {
			MTLFunctionConstant *c = fc[k];
			if (c == nil) {
				continue;
			}
			index = c.index;
		}
		struct lvmtl_spec s[2];
		memset(s, 0, sizeof(s));
		s[0].id = (uint32_t)(3 + index);
		memcpy(&s[0].bits, [d[k] bytes], 8);
		s[1].id = (uint32_t)(3 + 65536 + index);
		s[1].bits = 1;
		[out appendBytes:s length:sizeof(s)];
	}
	return out;
}
