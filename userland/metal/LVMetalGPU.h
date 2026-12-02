/* lavender METAL-PLAN stage 3: LVMetal's GPU path (LVMetalGPU.m) - lvmtl in libOSMesa (dlopen) + the shader cache */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include "lvmtl.h"

/* the cache record (tools/metalcache.py) */
struct lvmc_rec {
	char name[64];
	uint32_t stage, nir_off, nir_size;
	uint8_t nbuf, ntex, nsamp, nemb;
	int8_t buf[16];
	struct { int8_t metal; uint8_t slot; } tex[16];
	struct { int8_t metal; uint8_t slot, emb, pad; } samp[16];
	struct { uint8_t s, t, r, mag, min, mip, norm, compare, aniso, border, p0, p1; float lod_min, lod_max; } emb[8];
} __attribute__((packed));

struct lvmtl_api {
	int (*init)(void);
	void *(*shader_create)(int, const void *, size_t);
	void *(*sampler_create)(const struct lvmtl_sampler_desc *);
	void *(*blend_create)(const struct lvmtl_blend_desc *);
	void *(*depth_create)(const struct lvmtl_depth_desc *);
	void (*state_destroy)(void *, int);
	lvmtl_res *(*buffer_create)(size_t, void **);
	lvmtl_res *(*texture_create)(unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned);
	lvmtl_res *(*texture_iosurface)(uint32_t, unsigned);
	void (*texture_upload)(lvmtl_res *, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned,
	                       const void *, size_t, size_t);
	void (*res_destroy)(lvmtl_res *);
	void (*pass_begin)(const struct lvmtl_pass *);
	void (*draw)(const struct lvmtl_draw *);
	void (*pass_end)(void);
	void (*flush)(int);
};

/* NULL: CPU-only (no libOSMesa entry points, no GPU in this process, or boot-arg lv_metal_gpu=0) */
const struct lvmtl_api *lv_gpu(void);
/* the cache record of a function (stage 0 vertex, 1 fragment), NULL when not cached */
const struct lvmc_rec *lv_shader_rec(NSString *name, unsigned stage);
/* the gallium shader of a cache record (made once, kept) */
void *lv_shader(const struct lvmc_rec *rec);
int lv_bootarg(const char *name, int def);

@protocol LVGPUResource
- (lvmtl_res *)lv_gpuRes;     /* uploads pending CPU writes (textures) */
@end
