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
#include <mach/mach.h>

/* private: a specialized _MTLFunctionInternal keeps the MTLFunctionConstantValues it was made with */
@interface NSObject (LVMetalPrivate)
- (id)baseFunctionConstantValues;
@end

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
	if (m == MAP_FAILED || memcmp(m, "LVMC0003", 8) != 0) {
		fprintf(stderr, "LVMetal: shader cache unreadable (want LVMC0003)\n");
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

/*
 * Watchdog (boot-arg lv_metal_watch, default 1): AegirPoster sometimes stays busy without asking the device for
 * anything (runs mtd, mtg, mtk, mtl), so PosterBoard's editor waits for its first frame for ever. When no command
 * buffer has been committed 15 s after the GPU path came up, and twice more 20 s apart, the stacks of all threads
 * of the process are written out (frames by frame pointer; symbols by dladdr after the threads run again).
 */
volatile unsigned lv_commits;

static void
lv_dump_threads(const char *why)
{
	thread_act_array_t th;
	mach_msg_type_number_t n = 0;
	if (task_threads(mach_task_self(), &th, &n) != KERN_SUCCESS) {
		return;
	}
	thread_t me = mach_thread_self();
	enum { NF = 24, NT = 48 };
	static uint64_t fr[NT][NF];
	unsigned nf[NT];
	memset(nf, 0, sizeof(nf));
	for (mach_msg_type_number_t i = 0; i < n && i < NT; i++) {
		if (th[i] == me || thread_suspend(th[i]) != KERN_SUCCESS) {
			continue;
		}
		arm_thread_state64_t st;
		mach_msg_type_number_t cnt = ARM_THREAD_STATE64_COUNT;
		if (thread_get_state(th[i], ARM_THREAD_STATE64, (thread_state_t)&st, &cnt) == KERN_SUCCESS) {
			fr[i][nf[i]++] = (uint64_t)arm_thread_state64_get_pc(st);
			fr[i][nf[i]++] = (uint64_t)arm_thread_state64_get_lr(st);
			uint64_t fp = (uint64_t)arm_thread_state64_get_fp(st);
			while (nf[i] < NF && fp != 0 && (fp & 7) == 0) {
				uint64_t pair[2];
				vm_size_t got = 0;
				if (vm_read_overwrite(mach_task_self(), (vm_address_t)fp, sizeof(pair), (vm_address_t)pair, &got) != KERN_SUCCESS ||
				    got != sizeof(pair) || pair[1] == 0) {
					break;
				}
				fr[i][nf[i]++] = pair[1] & 0x0000000fffffffffull;     /* (pointer authentication bits off) */
				if (pair[0] <= fp) {
					break;
				}
				fp = pair[0];
			}
		}
		thread_resume(th[i]);
	}
	fprintf(stderr, "LVMetal: watch (%s): %u threads\n", why, (unsigned)n);
	for (mach_msg_type_number_t i = 0; i < n && i < NT; i++) {
		char line[1600];
		size_t o = (size_t)snprintf(line, sizeof(line), "LVMetal: thread %u:", (unsigned)i);
		for (unsigned k = 0; k < nf[i] && o < sizeof(line) - 80; k++) {
			Dl_info di;
			uint64_t a = fr[i][k] & 0x0000000fffffffffull;
			if (dladdr((const void *)(uintptr_t)a, &di) != 0 && di.dli_sname != NULL) {
				o += (size_t)snprintf(line + o, sizeof(line) - o, " %s+%llu", di.dli_sname,
				    (unsigned long long)(a - (uint64_t)(uintptr_t)di.dli_saddr));
			} else {
				o += (size_t)snprintf(line + o, sizeof(line) - o, " %#llx", (unsigned long long)a);
			}
		}
		fprintf(stderr, "%s\n", line);
	}
	for (mach_msg_type_number_t i = 0; i < n; i++) {
		mach_port_deallocate(mach_task_self(), th[i]);
	}
	mach_port_deallocate(mach_task_self(), me);
	vm_deallocate(mach_task_self(), (vm_address_t)th, n * sizeof(th[0]));
}

static void
lv_watch(int left)
{
	dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (left == 3 ? 15 : 20) * NSEC_PER_SEC),
	    dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
		if (lv_commits == 0) {
			lv_dump_threads("no commit yet");
		}
		if (left > 1 && lv_commits == 0) {
			lv_watch(left - 1);
		}
	});
}

/*
 * An uncaught ObjC exception in a Metal process: the reason and the whole call stack, a line a frame (the log
 * library's own message is cut at 480 bytes). The handler that was there before runs afterwards.
 */
static NSUncaughtExceptionHandler *lv_prev_exc;

static void
lv_exception(NSException *e)
{
	fprintf(stderr, "LVMetal: exception %s: %s\n", e.name.UTF8String ?: "?", e.reason.UTF8String ?: "?");
	unsigned i = 0;
	for (NSNumber *n in e.callStackReturnAddresses) {
		uintptr_t a = (uintptr_t)n.unsignedLongLongValue;
		Dl_info di;
		if (dladdr((const void *)a, &di) != 0 && di.dli_sname != NULL) {
			const char *img = di.dli_fname != NULL ? strrchr(di.dli_fname, '/') : NULL;
			fprintf(stderr, "LVMetal:  %2u %#lx %s+%lu (%s)\n", i, (unsigned long)a, di.dli_sname,
			    (unsigned long)(a - (uintptr_t)di.dli_saddr), img != NULL ? img + 1 : "?");
		} else {
			fprintf(stderr, "LVMetal:  %2u %#lx\n", i, (unsigned long)a);
		}
		i++;
	}
	if (lv_prev_exc != NULL) {
		lv_prev_exc(e);
	}
}

void
lv_exception_handler(void)
{
	lv_prev_exc = NSGetUncaughtExceptionHandler();
	NSSetUncaughtExceptionHandler(lv_exception);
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
		SYM(res_destroy); SYM(pass_begin); SYM(draw); SYM(pass_end); SYM(flush); SYM(dispatch); SYM(texture_download); SYM(texture_copy); SYM(shader_spirv2); SYM(spirv_nir);
#undef SYM
		if (api.init == NULL || api.flush == NULL || api.draw == NULL || api.shader_spirv == NULL) {
			fprintf(stderr, "LVMetal: libOSMesa has no lvmtl entry points\n");
			return;
		}
		ok = api.init();
		fprintf(stderr, "LVMetal: GPU path %s\n", ok ? "on" : "not available (lvmtl_init failed)");
		if (ok) {
			int ir3dbg = lv_bootarg("lv_metal_ir3dbg", 0);
			void (*setdbg)(unsigned) = dlsym(h, "lvmtl_set_debug");
			if (ir3dbg != 0 && setdbg != NULL) {
				setdbg((unsigned)ir3dbg);
			}
			/* a5xx atomics: source order (userland/mesa/freedreno-a5xx-atomic.patch) */
			void (*setatomic)(int) = dlsym(h, "lvmtl_set_atomic");
			if (setatomic != NULL) {
				setatomic(lv_bootarg("lv_metal_atomic", 0));
			}
			void (*cstest)(void) = dlsym(h, "lvmtl_cstest");
			if (lv_bootarg("lv_metal_cstest", 0) && cstest != NULL) {
				cstest();
			}
			lv_load_cache();
			/*
			 * T9 (lv_metal_cstest=2): the real MPS kernel F11H from the cache, with resources as T6-T8 (which pass) and a
			 * parameter buffer starting as Pride's did (281x91); faults like Pride's dispatches (FAR 0x41a800) or not.
			 */
			/* T12 (lv_metal_cstest=7): Pride's setup kernel from the cache, as Pride runs it (particles 160 KB, params) */
			if (lv_bootarg("lv_metal_cstest", 0) == 7 && setdbg != NULL) {
				setdbg(0x80000000u | (unsigned)lv_bootarg("lv_metal_ir3dbg", 0));
				const struct lvmc_rec *r = NULL;
				for (uint32_t i = 0; i < nrecs; i++) {
					if (recs[i].stage == 2 && strcmp(recs[i].name, "setup") == 0) {
						r = &recs[i];
					}
				}
				struct lvmtl_spec sp[3] = { { .id = 0, .bits = 32 }, { .id = 1, .bits = 1 }, { .id = 2, .bits = 1 } };
				void *cs = r != NULL && r->lib < nlibs ? api.shader_spirv(2, (const uint32_t *)(cache + lib_off[r->lib]),
				    lib_size[r->lib] / 4, "setup", sp, 3) : NULL;
				void *m0 = NULL, *m1 = NULL;
				lvmtl_res *b0 = api.buffer_create(163840, &m0), *b1 = api.buffer_create(16384, &m1);
				fprintf(stderr, "LVMetal: T12 setup: rec %p shader %p nbuf %u\n", (const void *)r, cs, r ? r->nbuf : 0);
				if (cs != NULL && b0 != NULL && b1 != NULL) {
					static const uint32_t params[4] = { 0x43bb8000, 0x444b0000, 4, 64 };
					memset(m0, 0, 163840);
					memset(m1, 0, 16384);
					memcpy(m1, params, sizeof(params));
					struct lvmtl_dispatch d;
					memset(&d, 0, sizeof(d));
					d.cs.shader = cs;
					d.cs.nbuf = 2;
					d.cs.ptr[0] = 0;
					d.cs.ptr[1] = 1ull << 32;
					d.ssbo[0] = b0;
					d.ssbo[1] = b1;
					d.nssbo = 2;
					d.grid[0] = 128; d.grid[1] = 1; d.grid[2] = 1;
					d.block[0] = 32; d.block[1] = 1; d.block[2] = 1;
					api.dispatch(&d);
					const uint32_t *w = m0;
					unsigned nz = 0;
					for (unsigned k = 0; k < 163840 / 4; k++) {
						nz += w[k] != 0;
					}
					fprintf(stderr, "LVMetal: T12 setup done: CPU view %u words not 0 (%08x %08x %08x %08x)\n", nz, w[0], w[1], w[2], w[3]);
				}
			}
			if (lv_bootarg("lv_metal_cstest", 0) >= 2 && lv_bootarg("lv_metal_cstest", 0) <= 6 && setdbg != NULL) {
				setdbg(0x80000000u);            /* (dispatches waited for, SSBOs read back) */
				const struct lvmc_rec *r = NULL;
				for (uint32_t i = 0; i < nrecs; i++) {
					if (recs[i].stage == 2 && strcmp(recs[i].name, "F11H") == 0) {
						r = &recs[i];
					}
				}
				struct lvmtl_spec sp[3] = { { .id = 0, .bits = 32 }, { .id = 1, .bits = 4 }, { .id = 2, .bits = 1 } };
				void *cs = r != NULL && r->lib < nlibs ? api.shader_spirv(2, (const uint32_t *)(cache + lib_off[r->lib]),
				    lib_size[r->lib] / 4, "F11H", sp, 3) : NULL;
				void *map = NULL;
				lvmtl_res *pb = api.buffer_create(16384, &map);
				lvmtl_res *src = api.texture_create(10, 2, 281, 609, 1, 1, 1, 1 | 4);         /* R8, read + render target */
				/* the output: BGRA, or with lv_metal_cstest=4 R16Float as Pride's (pipe format 80) */
				lvmtl_res *dst = api.texture_create(lv_bootarg("lv_metal_cstest", 0) == 4 ? 25 : 80, 2, 281, 91, 1, 1, 1, 1 | 2);
				struct lvmtl_sampler_desc sd = { .mag = 1, .min = 1, .normalized = 1, .lod_max = 1000.0f };
				if (lv_bootarg("lv_metal_cstest", 0) == 6) {
					sd.s = sd.t = sd.r = 4;         /* ClampToZero: a border colour (MPS's edge mode) */
				}
				void *smp = api.sampler_create(&sd);
				fprintf(stderr, "LVMetal: T9 F11H: rec %p shader %p buf %p src %p dst %p\n", (const void *)r, cs, (void *)pb,
				    (void *)src, (void *)dst);
				if (cs != NULL && pb != NULL && map != NULL && src != NULL && dst != NULL) {
					/* Pride's first dispatch's parameters (run cst4); lv_metal_cstest=3: without the two 64-bit values at +0x50 */
					uint32_t head[32] = { 0x005b0119, 0, 0, 0xc0e00000, 0x3f800000, 0, 0, 0, 0, 0x3f800000, 0, 0, 0x3dffc58e, 0x3dd0d956,
						0x3dae5d6e, 0x3d8e12d9, 0x3d640606, 0x3d2393de, 0x3cbc8f89, 0, 0x6d9012c0, 1, 0x04d08028, 1, 0, 0, 0, 0,
						0x3f800000, 0, 0, 0 };
					if (lv_bootarg("lv_metal_cstest", 0) == 3) {
						head[20] = head[21] = head[22] = head[23] = 0;
					}
					memset(map, 0, 16384);
					memcpy(map, head, sizeof(head));
					struct lvmtl_dispatch d;
					memset(&d, 0, sizeof(d));
					d.cs.shader = cs;
					d.cs.nbuf = 1;
					d.cs.ptr[0] = 0;
					d.cs.tex[2] = src;
					d.cs.ntex = 3;
					d.cs.img[1] = dst;
					d.cs.nimg = 2;
					d.cs.samp[3] = smp;
					d.cs.nsamp = 4;
					d.ssbo[0] = pb;
					d.nssbo = 1;
					d.grid[0] = 9; d.grid[1] = 23; d.grid[2] = 1;
					d.block[0] = 32; d.block[1] = 4; d.block[2] = 1;
					if (lv_bootarg("lv_metal_cstest", 0) == 5) {
						/* as Pride: a render pass into the R8 texture the kernel samples, not flushed, then the dispatch */
						struct lvmtl_pass p;
						memset(&p, 0, sizeof(p));
						p.color[0] = src;
						p.load[0] = 2;
						p.clear[0][0] = 0.5f;
						p.width = 281;
						p.height = 609;
						api.pass_begin(&p);
						api.pass_end();
						fprintf(stderr, "LVMetal: T9 after a cleared pass into its source\n");
					}
					api.dispatch(&d);
					fprintf(stderr, "LVMetal: T9 F11H dispatched (a reset above means it faulted)\n");
				}
			}
			if (lv_bootarg("lv_metal_watch", 1)) {
				lv_watch(3);
			}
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

int
lv_tex_index(const struct lvmc_rec *rec, unsigned i, NSData *specs)
{
	int m = rec->tex[i].metal;
	if (m > -2000) {
		return m;
	}
	uint32_t id = 3 + (uint32_t)(-(m + 2000));       /* Iridium: function constant n is SpecId 3 + n */
	const struct lvmtl_spec *sp = specs.bytes;
	for (NSUInteger k = 0; k < specs.length / sizeof(*sp); k++) {
		if (sp[k].id == id) {
			return (int)(int32_t)sp[k].bits;
		}
	}
	return -1;
}

void *
lv_shader(const struct lvmc_rec *rec, NSData *specs)
{
	return lv_shader_map(rec, specs, NULL);
}

void *
lv_shader_map(const struct lvmc_rec *rec, NSData *specs, NSData **mapOut)
{
	static NSMutableDictionary *made, *maps;
	static NSLock *lock;
	static dispatch_once_t once;
	dispatch_once(&once, ^{
		lock = [NSLock new];
		made = [NSMutableDictionary dictionary];
		maps = [NSMutableDictionary dictionary];
	});
	uint32_t i = (uint32_t)(rec - recs);
	NSMutableData *key = [NSMutableData dataWithBytes:&i length:4];
	if (specs != nil) {
		[key appendData:specs];
	}
	[lock lock];
	NSValue *v = made[key];
	void *s = [v isKindOfClass:[NSValue class]] ? v.pointerValue : NULL;
	/*
	 * A big library (VideoToolbox's transfer kernel, 3.5 MB of SPIR-V) takes seconds to specialize: it is made on a
	 * queue of its own while the caller goes on without it (a dispatch is skipped), else the extension is killed for
	 * not checking in (CollectionsPoster, run vta). made[key] is NSNull until then.
	 */
	static dispatch_queue_t slow;
	if (slow == nil) {
		slow = dispatch_queue_create("lvmetal.shaders", DISPATCH_QUEUE_SERIAL);
	}
	unsigned nspecs = (unsigned)(specs.length / sizeof(struct lvmtl_spec));
	/*
	 * ... and kept on disk (the process's temporary directory, by function and constants): VideoToolbox transfers on
	 * the main thread right after CollectionsPoster starts, before the background specialization (45 s) is done, so
	 * only the next start can use it - from the file, at once (runs vtg-vti).
	 */
	NSString *file = nil;
	if (v == nil && nspecs != 0 && rec->lib < nlibs && lib_size[rec->lib] > (1u << 20) && api.spirv_nir != NULL) {
		uint64_t h = 1469598103934665603ull ^ 2;     /* (2: since all constants are passed, not the first 256) */
		const uint8_t *kb = key.bytes;
		for (NSUInteger k = 0; k < key.length; k++) {
			h = (h ^ kb[k]) * 1099511628211ull;
		}
		for (unsigned k = 0; k < 64 && rec->name[k]; k++) {
			h = (h ^ (uint8_t)rec->name[k]) * 1099511628211ull;
		}
		file = [NSTemporaryDirectory() stringByAppendingPathComponent:[NSString stringWithFormat:@"lvmtl-%016llx.nir",
		    (unsigned long long)h]];
		NSData *disk = [NSData dataWithContentsOfFile:file];
		if (disk.length > LVMTL_SLOTMAP_SIZE) {
			CFAbsoluteTime t0 = CFAbsoluteTimeGetCurrent();
			s = api.shader_create((int)rec->stage, (const uint8_t *)disk.bytes + LVMTL_SLOTMAP_SIZE, disk.length - LVMTL_SLOTMAP_SIZE);
			if (s != NULL) {
				maps[key] = [disk subdataWithRange:NSMakeRange(0, LVMTL_SLOTMAP_SIZE)];
				made[key] = [NSValue valueWithPointer:s];
				fprintf(stderr, "LVMetal: shader %s from %s (%.1f ms)\n", rec->name, file.lastPathComponent.UTF8String,
				    (CFAbsoluteTimeGetCurrent() - t0) * 1e3);
				if (mapOut != NULL) {
					*mapOut = maps[key];
				}
				[lock unlock];
				return s;
			}
		}
	}
	if (v == nil && nspecs != 0 && rec->lib < nlibs && lib_size[rec->lib] > (1u << 20) && api.spirv_nir != NULL) {
		made[key] = [NSNull null];
		NSData *keyCopy = [key copy], *specCopy = [specs copy];
		dispatch_async(slow, ^{
			char name[65];
			memcpy(name, rec->name, 64);
			name[64] = 0;
			uint8_t map[LVMTL_SLOTMAP_SIZE];
			CFAbsoluteTime t0 = CFAbsoluteTimeGetCurrent();
			size_t sz = 0;
			void *nir = api.spirv_nir((int)rec->stage, (const uint32_t *)(cache + lib_off[rec->lib]),
			    lib_size[rec->lib] / 4, name, specCopy.bytes, nspecs, map, &sz);
			void *made1 = nir != NULL ? api.shader_create((int)rec->stage, nir, sz) : NULL;
			if (nir != NULL && made1 != NULL && file != nil) {
				NSMutableData *disk = [NSMutableData dataWithBytes:map length:sizeof(map)];
				[disk appendBytes:nir length:sz];
				BOOL ok = [disk writeToFile:file atomically:YES];
				fprintf(stderr, "LVMetal: shader %s kept in %s (%zu bytes): %s\n", rec->name, file.lastPathComponent.UTF8String,
				    sz, ok ? "ok" : "not written");
			}
			free(nir);
			[lock lock];
			maps[keyCopy] = [NSData dataWithBytes:map length:sizeof(map)];
			made[keyCopy] = [NSValue valueWithPointer:made1];
			[lock unlock];
			fprintf(stderr, "LVMetal: shader %s (%u constants, in the background) -> %p (%.1f ms)\n", rec->name, nspecs / 2,
			    made1, (CFAbsoluteTimeGetCurrent() - t0) * 1e3);
		});
		[lock unlock];
		if ([NSThread isMainThread]) {
			return NULL;
		}
		dispatch_sync(slow, ^{ });      /* (off the main thread the caller waits for it: no dispatch lost) */
		return lv_shader_map(rec, specs, mapOut);
	}
	if ([v isKindOfClass:[NSNull class]]) {
		[lock unlock];
		if ([NSThread isMainThread]) {
			return NULL;        /* (still being made) */
		}
		dispatch_sync(slow, ^{ });
		return lv_shader_map(rec, specs, mapOut);
	}
	if (v == nil) {
		CFAbsoluteTime t0 = CFAbsoluteTimeGetCurrent();
		unsigned n = (unsigned)(specs.length / sizeof(struct lvmtl_spec));
		if (n == 0) {
			s = api.shader_create((int)rec->stage, cache + rec->nir_off, rec->nir_size);
		} else if (rec->lib < nlibs && lib_size[rec->lib] != 0) {
			char name[65];
			memcpy(name, rec->name, 64);
			name[64] = 0;
			if (api.shader_spirv2 != NULL) {
				uint8_t map[LVMTL_SLOTMAP_SIZE];
				s = api.shader_spirv2((int)rec->stage, (const uint32_t *)(cache + lib_off[rec->lib]), lib_size[rec->lib] / 4,
				    name, specs.bytes, n, map);
				maps[key] = [NSData dataWithBytes:map length:sizeof(map)];
			} else {
				s = api.shader_spirv((int)rec->stage, (const uint32_t *)(cache + lib_off[rec->lib]), lib_size[rec->lib] / 4,
				    name, specs.bytes, n);
			}
		}
		made[key] = [NSValue valueWithPointer:s];
		fprintf(stderr, "LVMetal: shader %s (%u constants) -> %p (%.1f ms)\n", rec->name, n / 2, s,
		    (CFAbsoluteTimeGetCurrent() - t0) * 1e3);
	}
	if (mapOut != NULL) {
		*mapOut = maps[key];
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

/* hooked: the constant-value setters, per class that has them (Metal's image: MTLFunctionConstantValues and its
 * MTLFunctionConstantValuesInternal). A specialized function keeps its values object (-baseFunctionConstantValues). */
#define LV_MAXHOOK 8
#define LV_KINDS 3
static struct { __unsafe_unretained Class c; IMP orig; } hk[LV_KINDS][LV_MAXHOOK];
static unsigned nhk[LV_KINDS];

/*
 * The original of a hooked method. A subclass's original may call super on the same object, which lands in the
 * superclass's hook: the search then starts above the class already used (per thread and object), so the chain runs
 * once (no loop). Any other call starts from the object's class. LV_CALL wraps the call and puts the cursor back.
 */
static __thread __unsafe_unretained Class lv_cur[LV_KINDS];
static __thread void *lv_cur_obj[LV_KINDS];

static IMP
lv_orig(int kind, id self)
{
	BOOL again = lv_cur[kind] != Nil && lv_cur_obj[kind] == (__bridge void *)self;
	Class start = again ? class_getSuperclass(lv_cur[kind]) : object_getClass(self);
	lv_cur_obj[kind] = (__bridge void *)self;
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

#define LV_CALL(kind, expr) do { __unsafe_unretained Class lv_saved = lv_cur[kind]; void *lv_saved_obj = lv_cur_obj[kind]; \
	expr; lv_cur[kind] = lv_saved; lv_cur_obj[kind] = lv_saved_obj; } while (0)

static void
h_setIdx(id self, SEL _cmd, const void *value, MTLDataType type, NSUInteger index)
{
	lv_record_value(self, @(index), value, type);
	LV_CALL(0, ((void (*)(id, SEL, const void *, MTLDataType, NSUInteger))lv_orig(0, self))(self, _cmd, value, type, index));
}

static void
h_setRange(id self, SEL _cmd, const void *values, MTLDataType type, NSRange range)
{
	unsigned sz = lv_type_size(type);
	for (NSUInteger i = 0; i < range.length && sz != 0; i++) {
		lv_record_value(self, @(range.location + i), (const uint8_t *)values + i * sz, type);
	}
	LV_CALL(1, ((void (*)(id, SEL, const void *, MTLDataType, NSRange))lv_orig(1, self))(self, _cmd, values, type, range));
}

static void
h_setName(id self, SEL _cmd, const void *value, MTLDataType type, NSString *name)
{
	lv_record_value(self, [name copy], value, type);
	LV_CALL(2, ((void (*)(id, SEL, const void *, MTLDataType, NSString *))lv_orig(2, self))(self, _cmd, value, type, name));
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
	/*
	 * No hooks for now: hooking the setters of MTLFunctionConstantValuesInternal looped (AegirPoster spun at 30-40 %
	 * CPU and never drew, runs mtd/mtg). Look at what the values object offers instead (run mth).
	 */
	(void)h_setIdx;
	(void)h_setRange;
	(void)h_setName;
	Class ic = objc_getClass("MTLFunctionConstantValuesInternal");
	for (Class c = ic; c != Nil && c != [NSObject class]; c = class_getSuperclass(c)) {
		unsigned n = 0;
		Method *ms = class_copyMethodList(c, &n);
		for (unsigned i = 0; i < n; i++) {
			fprintf(stderr, "LVMetal: cv %s -%s %s\n", class_getName(c), sel_getName(method_getName(ms[i])),
			    method_getTypeEncoding(ms[i]) ?: "");
		}
		free(ms);
		Ivar *iv = class_copyIvarList(c, &n);
		for (unsigned i = 0; i < n; i++) {
			fprintf(stderr, "LVMetal: cv %s ivar %s %s\n", class_getName(c), ivar_getName(iv[i]), ivar_getTypeEncoding(iv[i]) ?: "");
		}
		free(iv);
	}
}

/* the constants a values object sets, for the constants `base` declares, as struct lvmtl_spec pairs (nil: none set) */
static NSData *
lv_specs_from(id cv, id base)
{
	SEL get = sel_registerName("constantValueWithFunctionConstant:");
	if (cv == nil || base == nil || ![cv respondsToSelector:get]) {
		return nil;
	}
	NSDictionary *fc = [base respondsToSelector:@selector(functionConstantsDictionary)] ? [base functionConstantsDictionary] : nil;
	NSMutableData *out = [NSMutableData data];
	unsigned set = 0;
	for (MTLFunctionConstant *c in fc.allValues) {
		const void *p = ((const void *(*)(id, SEL, id))objc_msgSend)(cv, get, c);
		if (p == NULL) {
			continue;
		}
		struct lvmtl_spec sp[2];
		memset(sp, 0, sizeof(sp));
		sp[0].id = (uint32_t)(3 + c.index);
		unsigned sz = lv_type_size(c.type);
		memcpy(&sp[0].bits, p, sz != 0 && sz <= 8 ? sz : 4);
		sp[1].id = (uint32_t)(3 + 65536 + c.index);
		sp[1].bits = 1;
		[out appendBytes:sp length:sizeof(sp)];
		set++;
	}
	static int said;
	if (said++ < 8) {
		fprintf(stderr, "LVMetal: %s: %u of %lu constants set\n", [[base name] UTF8String], set, (unsigned long)fc.count);
		/* boot-arg lv_metal_specdump=1: the values, for spv2ir3 -s id=value on the host */
		if (lv_bootarg("lv_metal_specdump", 0) && said == 1) {
			const struct lvmtl_spec *sp = out.bytes;
			char line[400];
			int len = 0;
			for (NSUInteger k = 0; k < out.length / sizeof(*sp); k += 2) {
				len += snprintf(line + len, sizeof(line) - (size_t)len, " -s %u=%llu", sp[k].id, (unsigned long long)sp[k].bits);
				if (len > 120) {
					fprintf(stderr, "LVMetal: specs%s\n", line);
					len = 0;
				}
			}
			if (len) {
				fprintf(stderr, "LVMetal: specs%s\n", line);
			}
		}
	}
	return set != 0 ? out : nil;
}

static char kSpecs;     /* a specialized function's constants (struct lvmtl_spec pairs), from lv_spec_hooks */

/*
 * A function specialized through -[_MTLFunctionInternal newSpecializedFunctionWithDescriptor:...] (VideoToolbox's
 * transfer kernel; the compiler service does it) declares no constants and has no base values: the values are taken
 * from the descriptor there, against the base function, and kept on the result. Boot-arg lv_metal_spechook=0: off.
 */
void
lv_spec_hooks(void)
{
	static int done;
	if (done++ || !lv_bootarg("lv_metal_spechook", 1)) {
		return;
	}
	Class c = objc_getClass("_MTLFunctionInternal");
	SEL s1 = sel_registerName("newSpecializedFunctionWithDescriptor:destinationArchive:functionCache:error:");
	SEL s2 = sel_registerName("newSpecializedFunctionWithDescriptor:destinationArchive:functionCache:sync:completionHandler:");
	Method m1 = c != Nil ? class_getInstanceMethod(c, s1) : NULL;
	Method m2 = c != Nil ? class_getInstanceMethod(c, s2) : NULL;
	if (m1 != NULL) {
		IMP o1 = method_getImplementation(m1);
		method_setImplementation(m1, imp_implementationWithBlock(^id(id me, id desc, id arch, id cache, NSError **err) {
			id r = ((id (*)(id, SEL, id, id, id, NSError **))o1)(me, s1, desc, arch, cache, err);
			NSData *sp = r != nil ? lv_specs_from([desc valueForKey:@"constantValues"], me) : nil;
			if (sp != nil) {
				objc_setAssociatedObject(r, &kSpecs, sp, OBJC_ASSOCIATION_RETAIN);
			}
			return r;
		}));
	}
	if (m2 != NULL) {
		IMP o2 = method_getImplementation(m2);
		method_setImplementation(m2, imp_implementationWithBlock(^void(id me, id desc, id arch, id cache, BOOL sync, id handler) {
			NSData *sp = lv_specs_from([desc valueForKey:@"constantValues"], me);
			void (^h)(id, NSError *) = handler;
			void (^wrapped)(id, NSError *) = ^(id fn, NSError *e) {
				if (fn != nil && sp != nil) {
					objc_setAssociatedObject(fn, &kSpecs, sp, OBJC_ASSOCIATION_RETAIN);
				}
				if (h != nil) {
					h(fn, e);
				}
			};
			((void (*)(id, SEL, id, id, id, BOOL, id))o2)(me, s2, desc, arch, cache, sync, wrapped);
		}));
	}
	fprintf(stderr, "LVMetal: specialization hooks %s %s\n", m1 != NULL ? "sync" : "-", m2 != NULL ? "async" : "-");
}

NSData *
lv_function_specs(id<MTLFunction> f)
{
	NSData *kept = objc_getAssociatedObject(f, &kSpecs);
	if (kept != nil) {
		return kept;
	}
	id cv = [(id)f respondsToSelector:@selector(baseFunctionConstantValues)] ? [(id)f baseFunctionConstantValues] : nil;
	NSDictionary *d;
	if (cv == nil) {
		/* (once: where a function without base values keeps its constants: its class, ivars and selectors) */
		static int shown;
		if (shown++ < 2) {
			fprintf(stderr, "LVMetal: fn %s: class %s, %lu constants declared\n", [[(id)f name] UTF8String], object_getClassName(f),
			    (unsigned long)[(id)f functionConstantsDictionary].count);
			for (Class c = object_getClass(f); c != Nil && c != [NSObject class]; c = class_getSuperclass(c)) {
				unsigned n = 0;
				Ivar *iv = class_copyIvarList(c, &n);
				for (unsigned i = 0; i < n; i++) {
					fprintf(stderr, "LVMetal: fn %s ivar %s %s\n", class_getName(c), ivar_getName(iv[i]), ivar_getTypeEncoding(iv[i]) ?: "");
				}
				free(iv);
				Method *ms = class_copyMethodList(c, &n);
				for (unsigned i = 0; i < n; i++) {
					const char *nm = sel_getName(method_getName(ms[i]));
					if (1) {
						fprintf(stderr, "LVMetal: fn %s -%s %s\n", class_getName(c), nm, method_getTypeEncoding(ms[i]) ?: "");
					}
				}
				free(ms);
			}
		}
		return nil;
	}
	static int told;
	if (told++ < 6) {
		fprintf(stderr, "LVMetal: %s constants: %s %s\n", [[(id)f name] UTF8String], object_getClassName(cv),
		    [[[cv description] stringByReplacingOccurrencesOfString:@"\n" withString:@" "] UTF8String]);
	}
	@synchronized (cv) {
		d = [objc_getAssociatedObject(cv, &kVals) copy];
	}
	NSDictionary *fc = [(id)f respondsToSelector:@selector(functionConstantsDictionary)] ? [f functionConstantsDictionary] : nil;
	if (d.count == 0) {
		/*
		 * The values straight from the constant values object, one per constant the function declares
		 * (-constantValueWithFunctionConstant: of MTLFunctionConstantValuesInternal: a pointer to the value, NULL if
		 * not set). The setter hooks that filled kVals are off (they looped, runs mtd/mtg), so before this no
		 * function ever got its constants (VideoToolbox's transfer kernel: everything a constant picks was cut).
		 */
		SEL get = sel_registerName("constantValueWithFunctionConstant:");
		if (![cv respondsToSelector:get]) {
			return nil;
		}
		NSMutableData *out = [NSMutableData data];
		unsigned set = 0;
		for (MTLFunctionConstant *c in fc.allValues) {
			const void *p = ((const void *(*)(id, SEL, id))objc_msgSend)(cv, get, c);
			if (p == NULL) {
				continue;
			}
			struct lvmtl_spec sp[2];
			memset(sp, 0, sizeof(sp));
			sp[0].id = (uint32_t)(3 + c.index);
			unsigned sz = lv_type_size(c.type);
			memcpy(&sp[0].bits, p, sz != 0 && sz <= 8 ? sz : 4);
			sp[1].id = (uint32_t)(3 + 65536 + c.index);
			sp[1].bits = 1;
			[out appendBytes:sp length:sizeof(sp)];
			set++;
		}
		static int said;
		if (said++ < 8) {
			fprintf(stderr, "LVMetal: %s: %u of %lu constants set\n", [[(id)f name] UTF8String], set, (unsigned long)fc.count);
		}
		return set != 0 ? out : nil;
	}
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
