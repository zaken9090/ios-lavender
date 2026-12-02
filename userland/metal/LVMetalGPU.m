/*
 * lavender: METAL-PLAN stage 3 - LVMetal's GPU path.
 *
 * lvmtl (userland/metal/lvmtl.c, built into /usr/lib/libOSMesa.8.dylib) is found with dlopen/dlsym: without it, or
 * with boot-arg lv_metal_gpu=0, LVMetal stays on the CPU path of stage 1 (clears only). Shaders come from the cache
 * /System/Library/Extensions/LVMetal.bundle/shaders.lvmc (tools/metalcache.py on the host, installed by the kernel,
 * xnu 1228): serialized NIR per Metal function, plus where its buffers, textures and samplers go.
 */
#import "LVMetalGPU.h"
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
static uint32_t nrecs;
static const uint8_t *cache;
static size_t cache_size;

static void
lv_load_cache(void)
{
	const char *path = "/System/Library/Extensions/LVMetal.bundle/shaders.lvmc";
	int fd = open(path, O_RDONLY);
	struct stat st;
	if (fd < 0 || fstat(fd, &st) != 0 || st.st_size < 16) {
		fprintf(stderr, "LVMetal: no shader cache (%s)\n", path);
		if (fd >= 0) {
			close(fd);
		}
		return;
	}
	void *m = mmap(NULL, (size_t)st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
	close(fd);
	if (m == MAP_FAILED || memcmp(m, "LVMC0001", 8) != 0) {
		fprintf(stderr, "LVMetal: shader cache unreadable\n");
		return;
	}
	cache = m;
	cache_size = (size_t)st.st_size;
	memcpy(&nrecs, cache + 8, 4);
	if (16 + (size_t)nrecs * sizeof(struct lvmc_rec) > cache_size) {
		nrecs = 0;
	}
	recs = (const struct lvmc_rec *)(cache + 16);
	fprintf(stderr, "LVMetal: shader cache: %u functions\n", nrecs);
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
		SYM(init); SYM(shader_create); SYM(sampler_create); SYM(blend_create); SYM(depth_create); SYM(state_destroy);
		SYM(buffer_create); SYM(texture_create); SYM(texture_iosurface); SYM(texture_upload); SYM(res_destroy);
		SYM(pass_begin); SYM(draw); SYM(pass_end); SYM(flush);
#undef SYM
		if (api.init == NULL || api.flush == NULL || api.draw == NULL) {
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
lv_shader(const struct lvmc_rec *rec)
{
	static void *made[512];
	static NSLock *lock;
	static dispatch_once_t once;
	dispatch_once(&once, ^{ lock = [NSLock new]; });
	size_t i = (size_t)(rec - recs);
	if (i >= 512) {
		return NULL;
	}
	[lock lock];
	if (made[i] == NULL) {
		CFAbsoluteTime t0 = CFAbsoluteTimeGetCurrent();
		made[i] = api.shader_create(rec->stage == 1, cache + rec->nir_off, rec->nir_size);
		fprintf(stderr, "LVMetal: shader %s -> %p (%.1f ms)\n", rec->name, made[i], (CFAbsoluteTimeGetCurrent() - t0) * 1e3);
	}
	void *s = made[i];
	[lock unlock];
	return s;
}
