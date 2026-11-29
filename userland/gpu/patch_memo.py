"""lavender: is the start of every display frame the same draws as the frame before? (eagl.c, glmemo=1, stage 1)

A GL trace of home-screen page swipes: every display frame begins with the same ~13 draws into the canvas
(the wallpaper: a 256x1 gradient over the screen, five big shape textures, one offscreen group composited
back), ~11.6 of ~32 Mpx a frame. Stage 2 would skip that prefix and blit a copy of what it left. This is
stage 1, a measurement only - nothing drawn changes. Boot-arg glmemo=1 (default off: every hook is one test
of a global int, memo_on). With it, a line a second while display frames are drawn:

  redwood-gl: memo: F display frames, canvas E entries/frame (A Mpx), common prefix P entries (Q Mpx),
              L>=8 in N, L min a max b, base-free B; stale-ref S draws in T frames;
              unknown U draws, untracked C calls (last NAME), overflow O

  F         display frames presented in that second that had a frame before them to compare with
  E, A      draws + clears into the display target (the canvas) a frame, and their pixels (estimate, below)
  P, Q      L = how many of a frame's first canvas entries are the same as the previous frame's (the
            chain of their signatures is equal), averaged; Q = the pixels of those L entries
  N         frames with L >= 8;  a, b: the smallest and largest L
  B         frames whose first canvas entry needs nothing that was there before (a full-target colour clear,
            or a draw with blending off whose area covers the target) - the prefix is then the same picture
  S, T      stale refs: an offscreen texture first drawn into before canvas entry L (work stage 2 would skip)
            and sampled by a draw (or copy) at or after entry L of the same frame; S such samplings, T frames
  U         draws whose signature could not be made (program/location/texture tables full, a buffer object
            bound, an index range over 1M): they match nothing
  C, NAME   calls into generated entries that change state this does not follow (should be 0)
  O         per-frame lists full (64 offscreen textures drawn into, 512 samplings of them)

How. Per context (struct eagl .memo, allocated on the first call with glmemo=1, ~0.9 MB):
  - shadow state: enables (blend, scissor, stencil, depth, cull, dither, ...), blend func/equation/colour,
    colour mask, viewport, scissor box (only while enabled), depth/stencil/cull/alpha-func/line-width
    settings, generic vertex attribs; the clear colour/stencil/depth for clears only;
  - per program (name < 1024) a uniform hash: XOR of hash(location, kind, values) per location (< 32), and
    a link serial (glLinkProgram/glDeleteProgram reset both); a bigger program/location: no match;
  - per texture name (open hash, 16384, by canvas_map(name): the display's two names are the canvas) a
    content id ctid: glTexImage2D NULL = f(size, format) (fresh; zeros by patch_zero.py), with pixels =
    hash of the bytes GL reads (unpack row length/skip/alignment followed; > 16 MB: unique), sub-image /
    compressed alike, copies = f(source ctid, rectangle), mipmap = f(ctid); IOSurface textures a new id at
    texImageIOSurface/attachImage and every refill (surface_to_texture); shared shown surfaces add their
    seed when drawn with; delete forgets; parameters (filters, wraps, levels, anisotropy) beside it;
  - a draw: sig = mix(state, program + uniforms, for each bound unit (0-7) its ctid + parameters, the
    target's kind ("display" or "offscreen") and size - not its name nor what it holds -, mode, count,
    index type, indices relative to their minimum, and for each enabled attrib (0-7) size/type/normalized/
    stride and the bytes of [min..max] of the indices (DrawArrays: [first, first+count)); with no program
    also CoreAnimation's function, its numbers and the matrix eagl's own program uses);
    the target's ctid = mix(ctid, sig); a clear likewise, and a full colour clear sets f(size, sig);
  - into the display (a target image >= 1000x2000, as eagl counts it): chain[k] = mix(chain[k-1], sig),
    and the area: attrib 0's first two floats are pixels; GL_TRIANGLES with count a multiple of 6 =
    a quad per 6 (each quad's bbox), anything else the bbox of all; clipped to the target and the scissor
    (if on; the scissor's y is taken to count as the positions do).
Frame boundary: frame_end() (glFlush/glFinish/glFinishObjectAPPLE) that copies out a drawn display-sized
target, i.e. not the glskip-deferred mid-frame flush (who_defer): the display frame is compared there, and
whatever follows is the next frame. Offscreen draws are counted at their place among the canvas entries.

mkeagl.py emits EAGL_HOOK_<name>(context, args) / EAGL_HOOK_OTHER(context, offset) in the generated entries;
the macros are defined here, right before eagl_gen.h's table is included.

usage: python patch_memo.py EAGL_C   (after patch_dups.py; run by .github/workflows/userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


# ---- the switch, what the early code calls -----------------------------------------------------------
sub('''static unsigned dup_calls[5], dup_same[5];  /* lavender: program, unit, bind, matrix, attrib (patch_dups.py) */
''', '''static unsigned dup_calls[5], dup_same[5];  /* lavender: program, unit, bind, matrix, attrib (patch_dups.py) */
static int memo_on;                     /* lavender: boot-arg glmemo=1 - is a frame's start the last one's (patch_memo.py) */
struct memo;
enum {                                  /* (patch_memo.py) the state followed, a hash of the last call each */
	MEMO_BLENDFUNC, MEMO_BLENDEQ, MEMO_BLENDCOLOR, MEMO_COLORMASK, MEMO_VIEWPORT, MEMO_SCISSOR, MEMO_DEPTHFUNC,
	MEMO_DEPTHMASK, MEMO_DEPTHRANGE, MEMO_STENCILFUNC, MEMO_STENCILFUNC_BACK, MEMO_STENCILOP, MEMO_STENCILOP_BACK,
	MEMO_STENCILMASK, MEMO_STENCILMASK_BACK, MEMO_CULLFACE, MEMO_FRONTFACE, MEMO_ALPHAFUNC, MEMO_LINEWIDTH,
	MEMO_POLYOFFSET, MEMO_SAMPLECOVERAGE, MEMO_VATTR, MEMO_CLEARCOLOR = MEMO_VATTR + 8, MEMO_CLEARSTENCIL,
	MEMO_CLEARDEPTH, MEMO_SLOTS
};
static void memo_draw(struct eagl *e, GLenum mode, GLint first, GLsizei count, GLenum type, const void *indices);
static void memo_clear(struct eagl *e, GLbitfield mask);
static void memo_present(struct eagl *e);
static void memo_teximage(struct eagl *e, GLenum target, GLint level, GLint internal, GLsizei width, GLsizei height,
    GLenum format, GLenum type, const void *pixels);
static void memo_texsub(struct eagl *e, GLenum target, GLint level, GLint x, GLint y, GLsizei width, GLsizei height,
    GLenum format, GLenum type, const void *pixels);
static void memo_compressed(struct eagl *e, GLenum target, GLint level, GLenum internal, GLsizei width, GLsizei height,
    GLsizei size, const void *data);
static void memo_copy(struct eagl *e, GLenum target, GLint level, bool whole, GLint x0, GLint y0, GLint x, GLint y,
    GLsizei width, GLsizei height);
static void memo_tex_changed(struct eagl *e, GLuint texture);
static void memo_tex_delete(struct eagl *e, GLuint texture);
static void memo_surface(struct eagl *e, GLuint texture, bool shared, GLsizei width, GLsizei height);
static void memo_program(struct eagl *e, GLuint program);
static void memo_uniform(struct eagl *e, GLint location, const void *values, size_t bytes, unsigned kind);
static void memo_attrib_norm(struct eagl *e, GLuint index, GLboolean normalized);
''')
sub('''	unsigned plain_said;
};
''', '''	unsigned plain_said;
	struct memo *memo;              /* lavender: glmemo=1 (patch_memo.py) */
};
''')

# ---- the measurement ---------------------------------------------------------------------------------
MEMO = r'''
/*
 * lavender (patch_memo.py): glmemo=1 - a signature for every draw and clear, from a shadow of the state and
 * a content id for every texture; the display frame's canvas entries chained, and how many of them a frame
 * has in common with the one before. Nothing is changed; see patch_memo.py for the line it writes.
 */
#define MEMO_TEX_BITS   14
#define MEMO_TEXTURES   (1u << MEMO_TEX_BITS)  /* texture names followed (an open hash; deleted ones make room) */
#define MEMO_PROGRAMS   1024
#define MEMO_LOCATIONS  32
#define MEMO_CHAIN      256             /* a frame's canvas entries kept for the comparison */
#define MEMO_WRITES     64              /* offscreen textures drawn into in a frame, for stale refs */
#define MEMO_SAMPLES    512             /* ... and samplings of them */
#define MEMO_CAP_BLEND          (1u << 0)
#define MEMO_CAP_SCISSOR        (1u << 1)

struct memo_tex {
	uint64_t ctid;                  /* what it holds (0: not known yet) */
	GLuint name;                    /* the name (canvas_map()ed) */
	uint32_t wframe;                /* the frame (memo->frame + 1) it was last drawn into in, offscreen, ... */
	uint16_t par[8];                /* its parameters: mag, min, wrap s, wrap t, base, max level, anisotropy, last other */
	uint16_t w, h;                  /* level 0's size */
	uint8_t widx;                   /* ... and its place in writes[] then */
	uint8_t shared;                 /* an IOSurface's own memory, shown: its seed is part of what it holds */
	uint8_t used;                   /* 0 free, 1 in use, 2 deleted */
};

struct memo_entry {
	uint64_t chain, area;
};

struct memo {
	struct memo_tex tex[MEMO_TEXTURES];
	uint64_t uent[MEMO_PROGRAMS][MEMO_LOCATIONS];   /* each uniform's hash, by program and location */
	uint64_t uhash[MEMO_PROGRAMS], pgen[MEMO_PROGRAMS];
	uint8_t ubad[MEMO_PROGRAMS];    /* a location past the table: the program's draws match nothing */
	uint64_t serial;
	uint32_t caps;
	GLenum cap_other[8];
	uint8_t cap_other_on[8];
	uint64_t slot[MEMO_SLOTS];
	GLint scissor[4], unpack[4];    /* unpack: row length, skip rows, skip pixels, alignment */
	unsigned cmask, buffers, attr_on;
	uint8_t attr_norm[8];
	struct memo_entry entry[2][MEMO_CHAIN];         /* this frame's chain and the last one's */
	unsigned recorded[2], cur;
	unsigned entries;               /* this frame's canvas entries (past MEMO_CHAIN too) */
	uint64_t chain, area;
	bool have_prev, base_free;
	uint32_t frame;
	unsigned writes[MEMO_WRITES], nwrites;          /* the canvas entries before the first write of each */
	struct {
		uint8_t w;
		unsigned n;
	} samples[MEMO_SAMPLES];
	unsigned nsamples;
	/* a second's worth */
	uint64_t said, area_sum, prefix_area_sum;
	unsigned frames, entries_sum, prefix_sum, long_prefix, lmin, lmax, base_free_n, stale, stale_frames;
	unsigned unknown, untracked, last_other, overflow;
};

static inline uint64_t
memo_mix(uint64_t h, uint64_t v)
{
	h ^= v + 0x9e3779b97f4a7c15ull + (h << 6) + (h >> 2);
	h *= 0xbf58476d1ce4e5b9ull;
	return h ^ (h >> 31);
}

static uint64_t
memo_bytes(uint64_t h, const void *data, size_t n)
{
	const uint8_t *b = data;
	uint64_t w;
	size_t at = 0;

	for (; at + 8 <= n; at += 8) {
		memcpy(&w, b + at, 8);
		h = (h ^ w) * 0x9e3779b97f4a7c15ull;
		h ^= h >> 29;
	}
	w = 0;
	if (at < n) {
		memcpy(&w, b + at, n - at);
	}
	return memo_mix(memo_mix(h, w), (uint64_t)n);
}

static inline uint32_t
memo_f(GLfloat v)
{
	uint32_t u;

	memcpy(&u, &v, sizeof(u));
	return u;
}

/* glTexParameterf: an enum or a level as the number it is, anything else as its bits */
static uint32_t
memo_fparam(GLenum pname, GLfloat v)
{
	if (((pname >= 0x2800 && pname <= 0x2803) || pname == 0x813c || pname == 0x813d || pname == 0x84fe) &&
	    v > -1e9f && v < 1e9f) {
		return (uint32_t)(int64_t)v;
	}
	return memo_f(v);
}

static struct memo *
memo_get(struct eagl *e)
{
	static int failed;

	if (e == NULL) {
		return NULL;
	}
	if (e->memo == NULL && !failed) {
		if ((e->memo = calloc(1, sizeof(*e->memo))) == NULL) {
			failed = 1;
			say("redwood-gl: memo: no memory for %zu bytes: nothing measured@NL@", sizeof(struct memo));
			return NULL;
		}
		e->memo->caps = 1u << 5;                /* (dither: on from the start) */
		e->memo->cmask = 15;
		e->memo->unpack[3] = 4;
		e->memo->lmin = ~0u;
		say("redwood-gl: memo: following context %p (%zu bytes)@NL@", (void *)e, sizeof(struct memo));
	}
	return e->memo;
}

static uint64_t
memo_unique(struct memo *m)
{
	return memo_mix(0x6d656d6fu, ++m->serial);
}

static struct memo_tex *
memo_tex(struct memo *m, GLuint name)
{
	GLuint key = canvas_map(name);         /* (the display's two names are the canvas) */
	unsigned h = (unsigned)(key * 2654435761u) >> (32 - MEMO_TEX_BITS), tomb = ~0u;
	struct memo_tex *t;

	for (unsigned n = 0; n < MEMO_TEXTURES; n++, h = (h + 1) & (MEMO_TEXTURES - 1)) {
		t = &m->tex[h];
		if (t->used == 1 && t->name == key) {
			return t;
		}
		if (t->used == 2 && tomb == ~0u) {
			tomb = h;
		}
		if (t->used == 0) {
			break;
		}
	}
	if (tomb != ~0u) {
		t = &m->tex[tomb];
	} else if (m->tex[h].used == 0) {
		t = &m->tex[h];
	} else {
		return NULL;                    /* (full) */
	}
	memset(t, 0, sizeof(*t));
	t->name = key;
	t->used = 1;
	return t;
}

static uint64_t
memo_ctid(struct memo *m, struct memo_tex *t)
{
	if (t == NULL) {
		return memo_unique(m);
	}
	if (t->ctid == 0) {
		t->ctid = memo_unique(m);       /* (made where this did not see it: one picture not known) */
	}
	return t->ctid;
}

/* the texture bound to `target` on the active unit, as CoreAnimation has it */
static struct memo_tex *
memo_bound(struct memo *m, struct eagl *e, GLenum target, unsigned offset)
{
	if (target != GL_TEXTURE_2D || e->unit >= 8) {
		m->untracked++;
		m->last_other = offset;
		return NULL;
	}
	return memo_tex(m, e->bound[e->unit]);
}

static uint64_t
memo_tex_sig(struct memo *m, struct eagl *e, GLuint name, bool *unknown)
{
	struct memo_tex *t = memo_tex(m, name);
	uint64_t h, par[2];

	if (t == NULL) {
		*unknown = true;
		return 0;
	}
	memcpy(par, t->par, sizeof(par));
	h = memo_mix(memo_mix(memo_ctid(m, t), par[0]), par[1]);
	if (t->shared) {
		struct image *image = image_of(e, name);

		if (image != NULL && image->surface != NULL) {
			h = memo_mix(h, IOSurfaceGetSeed(image->surface));
		}
	}
	return h;
}

/* an offscreen texture drawn into, at its place among this frame's canvas entries (stale refs) */
static void
memo_wrote(struct memo *m, struct memo_tex *t)
{
	if (t == NULL || t->wframe == m->frame + 1) {
		return;
	}
	if (m->nwrites == MEMO_WRITES) {
		m->overflow++;
		return;
	}
	t->wframe = m->frame + 1;
	t->widx = (uint8_t)m->nwrites;
	m->writes[m->nwrites++] = m->entries;
}

static void
memo_sampled(struct memo *m, struct memo_tex *t)
{
	if (t == NULL || t->wframe != m->frame + 1) {
		return;
	}
	if (m->nsamples == MEMO_SAMPLES) {
		m->overflow++;
		return;
	}
	m->samples[m->nsamples].w = t->widx;
	m->samples[m->nsamples].n = m->entries;
	m->nsamples++;
}

/* bytes GL reads for an upload: hashed (up to 16 MB), else a new id */
static uint64_t
memo_pixels(struct memo *m, GLsizei width, GLsizei height, GLenum format, GLenum type, const void *pixels)
{
	size_t bpp = bytes_a_pixel(format, type), align = m->unpack[3] > 0 ? (size_t)m->unpack[3] : 1, row, pitch;
	const uint8_t *at;
	uint64_t h;

	if (pixels == NULL || (m->buffers & 4) || width <= 0 || height <= 0 || width > 16384 || height > 16384) {
		return memo_unique(m);
	}
	row = (size_t)width * bpp;
	pitch = (size_t)(m->unpack[0] > 0 ? m->unpack[0] : width) * bpp;
	pitch = (pitch + align - 1) / align * align;
	if (pitch * (size_t)height > (16u << 20)) {
		return memo_unique(m);
	}
	at = (const uint8_t *)pixels + (size_t)m->unpack[1] * pitch + (size_t)m->unpack[2] * bpp;
	h = memo_mix(0x91c5u, ((uint64_t)(uint32_t)width << 32) | (uint32_t)height);
	for (GLsizei y = 0; y < height; y++) {
		h = memo_bytes(h, at + (size_t)y * pitch, row);
	}
	return h;
}

/* what is drawn into: the display (a target image of its size, as eagl counts it), or offscreen */
static GLuint
memo_target(struct memo *m, struct eagl *e, bool *display, GLsizei *w, GLsizei *h)
{
	GLuint colour = e->framebuffer != 0 ? e->colour : 0;
	struct image *image = colour != 0 && e->image_count != 0 ? image_of(e, colour) : NULL;
	struct memo_tex *t;

	*display = image != NULL && image->target && image->width >= 1000 && image->height >= 2000;
	*w = *h = 0;
	if (image != NULL) {
		*w = image->width;
		*h = image->height;
	} else if (colour != 0 && (t = memo_tex(m, colour)) != NULL) {
		*w = t->w;
		*h = t->h;
	}
	return colour;
}

static uint64_t
memo_state(struct memo *m, struct eagl *e, bool clear, bool *unknown)
{
	uint64_t h = memo_mix(clear ? 0xc1eau : 0xd2a3u, m->caps);

	for (unsigned i = 0; i < 8 && m->cap_other[i] != 0; i++) {
		h = memo_mix(h, ((uint64_t)m->cap_other[i] << 1) | m->cap_other_on[i]);
	}
	for (unsigned i = 0; i < MEMO_SLOTS; i++) {
		if ((i == MEMO_SCISSOR && !(m->caps & MEMO_CAP_SCISSOR)) || (!clear && i >= MEMO_CLEARCOLOR)) {
			continue;
		}
		h = memo_mix(h, m->slot[i]);
	}
	if (!clear) {
		GLuint p = e->program;

		if (p >= MEMO_PROGRAMS || m->ubad[p]) {
			*unknown = true;
		} else {
			h = memo_mix(memo_mix(memo_mix(h, p), m->pgen[p]), m->uhash[p]);
		}
	}
	return h;
}

static inline unsigned
memo_index(const void *indices, GLenum type, GLint first, GLsizei i)
{
	if (indices == NULL) {
		return (unsigned)(first + i);
	}
	return type == 0x1403 ? ((const uint16_t *)indices)[i] : type == 0x1401 ? ((const uint8_t *)indices)[i] :
	    ((const uint32_t *)indices)[i];
}

static size_t
memo_attrib_size(GLint size, GLenum type)
{
	size_t n = size >= 1 && size <= 4 ? (size_t)size : 4;

	switch (type) {
	case 0x1400: case 0x1401:                       /* bytes */
		return n;
	case 0x1402: case 0x1403: case 0x140b: case 0x8d61:     /* shorts, half floats */
		return 2 * n;
	case 0x8368: case 0x8d9f:                       /* 2:10:10:10 */
		return 4;
	default:                                        /* floats, ints, fixed */
		return 4 * n;
	}
}

/* pixels a canvas draw covers: a quad per 6 corners of GL_TRIANGLES, else the bbox; clipped to target and scissor */
static uint64_t
memo_area(struct memo *m, struct eagl *e, GLenum mode, GLint first, GLsizei count, GLenum type, const void *indices,
    GLsizei tw, GLsizei th)
{
	const uint8_t *base = e->arrays[0].pointer;
	size_t stride = e->arrays[0].stride > 0 ? (size_t)e->arrays[0].stride : memo_attrib_size(e->arrays[0].size, 0x1406);
	float cx0 = 0, cy0 = 0, cx1 = (float)tw, cy1 = (float)th;
	GLsizei step = mode == GL_TRIANGLES && count % 6 == 0 ? 6 : count;
	uint64_t area = 0;

	if (base == NULL || !(m->attr_on & 1) || e->arrays[0].type != 0x1406 || e->arrays[0].size < 2 || tw <= 0 ||
	    th <= 0 || (m->buffers & 3) || count <= 0) {
		return 0;
	}
	if (m->caps & MEMO_CAP_SCISSOR) {
		float sx0 = (float)m->scissor[0], sy0 = (float)m->scissor[1];
		float sx1 = sx0 + (float)m->scissor[2], sy1 = sy0 + (float)m->scissor[3];

		cx0 = sx0 > cx0 ? sx0 : cx0;
		cy0 = sy0 > cy0 ? sy0 : cy0;
		cx1 = sx1 < cx1 ? sx1 : cx1;
		cy1 = sy1 < cy1 ? sy1 : cy1;
	}
	for (GLsizei at = 0; at + step <= count; at += step) {
		float lo[2] = { 1e30f, 1e30f }, hi[2] = { -1e30f, -1e30f }, x0, y0, x1, y1;

		for (GLsizei i = at; i < at + step; i++) {
			float p[2];

			memcpy(p, base + (size_t)memo_index(indices, type, first, i) * stride, sizeof(p));
			lo[0] = p[0] < lo[0] ? p[0] : lo[0];
			lo[1] = p[1] < lo[1] ? p[1] : lo[1];
			hi[0] = p[0] > hi[0] ? p[0] : hi[0];
			hi[1] = p[1] > hi[1] ? p[1] : hi[1];
		}
		x0 = lo[0] > cx0 ? lo[0] : cx0;
		y0 = lo[1] > cy0 ? lo[1] : cy0;
		x1 = hi[0] < cx1 ? hi[0] : cx1;
		y1 = hi[1] < cy1 ? hi[1] : cy1;
		if (x1 > x0 && y1 > y0) {
			area += (uint64_t)((x1 - x0) * (y1 - y0));
		}
	}
	return area;
}

/* the k-th draw or clear into the display this frame */
static void
memo_entry(struct memo *m, uint64_t sig, uint64_t area, bool covers)
{
	if (m->entries == 0) {
		m->base_free = covers;
	}
	m->chain = memo_mix(m->chain, sig);
	if (m->entries < MEMO_CHAIN) {
		m->entry[m->cur][m->entries].chain = m->chain;
		m->entry[m->cur][m->entries].area = area;
	}
	m->entries++;
	m->area += area;
}

static void
memo_draw(struct eagl *e, GLenum mode, GLint first, GLsizei count, GLenum type, const void *indices)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;
	bool unknown = false, display;
	GLsizei tw, th;
	GLuint target;
	unsigned lo = 0, hi = 0;
	uint64_t h, area;

	if (m == NULL || count <= 0) {
		return;
	}
	h = memo_state(m, e, false, &unknown);
	for (unsigned u = 0; u < 8; u++) {
		if (e->bound[u] != 0) {
			h = memo_mix(memo_mix(h, u), memo_tex_sig(m, e, e->bound[u], &unknown));
			memo_sampled(m, memo_tex(m, e->bound[u]));
		}
	}
	target = memo_target(m, e, &display, &tw, &th);
	h = memo_mix(h, display ? 0xd15b1a7u : target != 0 ? 0x0ff5c4eeu : 0x0u);
	h = memo_mix(h, ((uint64_t)(uint32_t)tw << 32) | (uint32_t)th);
	h = memo_mix(memo_mix(memo_mix(h, mode), (uint64_t)count), type);
	if (m->buffers & 3) {
		unknown = true;                 /* (a buffer object: the pointers would be offsets) */
	} else {
		if (indices != NULL) {
			uint64_t ih = 0x1du;

			lo = ~0u;
			for (GLsizei i = 0; i < count; i++) {
				unsigned v = memo_index(indices, type, 0, i);

				lo = v < lo ? v : lo;
				hi = v > hi ? v : hi;
			}
			for (GLsizei i = 0; i < count; i++) {
				ih = (ih ^ (uint64_t)(memo_index(indices, type, 0, i) - lo)) * 0x9e3779b97f4a7c15ull;
				ih ^= ih >> 29;
			}
			h = memo_mix(h, ih);
		} else {
			lo = (unsigned)first;
			hi = (unsigned)first + (unsigned)count - 1;
		}
		if (hi - lo >= (1u << 20)) {
			unknown = true;
		}
		for (unsigned a = 0; a < 8 && !unknown; a++) {
			const uint8_t *p = e->arrays[a].pointer;
			size_t elem, step;

			if (!(m->attr_on & (1u << a))) {
				continue;
			}
			if (p == NULL) {
				h = memo_mix(h, 0x9011u + a);
				continue;
			}
			elem = memo_attrib_size(e->arrays[a].size, e->arrays[a].type);
			step = e->arrays[a].stride > 0 ? (size_t)e->arrays[a].stride : elem;
			h = memo_mix(h, a | (uint64_t)(uint32_t)e->arrays[a].size << 8 | (uint64_t)e->arrays[a].type << 16 |
			    (uint64_t)m->attr_norm[a] << 40 | (uint64_t)step << 48);
			h = memo_bytes(h, p + (size_t)lo * step, (size_t)(hi - lo) * step + elem);
		}
	}
	if (e->program == 0) {
		/* (eagl draws these with programs of its own: plain_draw_begin()) */
		unsigned function = ca_context != NULL ? *(*(uint8_t **)((char *)ca_context + 0x10) + 0x10) : 90;

		h = memo_mix(h, function);
		if (function < 90) {
			h = memo_bytes(h, function_values[function], sizeof(function_values[function]));
		}
		if (e->matrix != NULL) {
			h = memo_bytes(h, e->matrix, 16 * sizeof(GLfloat));
		}
	}
	if (unknown) {
		m->unknown++;
		h = memo_unique(m);
	}
	t = target != 0 ? memo_tex(m, target) : NULL;
	if (t != NULL) {
		t->ctid = memo_mix(memo_ctid(m, t), h);
	}
	if (display) {
		area = memo_area(m, e, mode, first, count, type, indices, tw, th);
		memo_entry(m, h, area, !(m->caps & MEMO_CAP_BLEND) && m->cmask == 15 && area >= (uint64_t)tw * (uint64_t)th);
	} else if (target != 0) {
		memo_wrote(m, t);
	}
}

static void
memo_clear(struct eagl *e, GLbitfield mask)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;
	bool unknown = false, display, whole;
	GLsizei tw, th;
	GLuint target;
	uint64_t h, area;
	int x0 = 0, y0 = 0, x1, y1;

	if (m == NULL || (target = memo_target(m, e, &display, &tw, &th)) == 0) {
		return;
	}
	h = memo_mix(memo_mix(memo_state(m, e, true, &unknown), mask), ((uint64_t)(uint32_t)tw << 32) | (uint32_t)th);
	h = memo_mix(h, display ? 0xd15b1a7u : 0x0ff5c4eeu);
	x1 = tw;
	y1 = th;
	if (m->caps & MEMO_CAP_SCISSOR) {
		x0 = m->scissor[0] > x0 ? m->scissor[0] : x0;
		y0 = m->scissor[1] > y0 ? m->scissor[1] : y0;
		x1 = m->scissor[0] + m->scissor[2] < x1 ? m->scissor[0] + m->scissor[2] : x1;
		y1 = m->scissor[1] + m->scissor[3] < y1 ? m->scissor[1] + m->scissor[3] : y1;
	}
	area = x1 > x0 && y1 > y0 ? (uint64_t)(x1 - x0) * (uint64_t)(y1 - y0) : 0;
	whole = (mask & GL_COLOR_BUFFER_BIT) && m->cmask == 15 && tw > 0 && th > 0 && area == (uint64_t)tw * (uint64_t)th;
	t = memo_tex(m, target);
	if (t != NULL) {
		t->ctid = whole ? memo_mix(0xc1ea4edu, h) : memo_mix(memo_ctid(m, t), h);
	}
	if (display) {
		memo_entry(m, h, area, whole);
	} else {
		memo_wrote(m, t);
	}
}

/* frame_end(): a display frame goes out (not put off) - compared with the one before; what follows is the next */
static void
memo_present(struct eagl *e)
{
	struct memo *m = e->memo;
	bool shown = false;
	uint64_t now;

	if (m == NULL) {
		return;
	}
	for (unsigned i = 0; i < e->image_count; i++) {
		struct image *image = &e->images[i];

		if (image->target && image->drawn && image->width >= 1000 && image->height >= 2000 &&
		    !(who_defer && image->mirror != 0)) {
			shown = true;
		}
	}
	if (!shown) {
		return;
	}
	{
		unsigned n = m->entries < MEMO_CHAIN ? m->entries : MEMO_CHAIN, before = m->recorded[m->cur ^ 1], l = 0, stale = 0;
		const struct memo_entry *mine = m->entry[m->cur], *last = m->entry[m->cur ^ 1];
		uint64_t prefix_area = 0;

		if (m->have_prev) {
			while (l < n && l < before && mine[l].chain == last[l].chain) {
				prefix_area += mine[l].area;
				l++;
			}
			for (unsigned i = 0; i < m->nsamples; i++) {
				stale += m->writes[m->samples[i].w] < l && m->samples[i].n >= l;
			}
			m->frames++;
			m->entries_sum += m->entries;
			m->area_sum += m->area;
			m->prefix_sum += l;
			m->prefix_area_sum += prefix_area;
			m->long_prefix += l >= 8;
			m->lmin = l < m->lmin ? l : m->lmin;
			m->lmax = l > m->lmax ? l : m->lmax;
			m->base_free_n += m->base_free;
			m->stale += stale;
			m->stale_frames += stale != 0;
		}
		m->recorded[m->cur] = n;
		m->cur ^= 1;
		m->have_prev = true;
	}
	m->entries = m->nwrites = m->nsamples = 0;
	m->chain = m->area = 0;
	m->base_free = false;
	m->frame++;
	now = now_us();
	if (now - m->said >= 1000000) {
		if (m->said != 0 && m->frames != 0) {
			double f = (double)m->frames;

			say("redwood-gl: memo: %u display frames, canvas %.1f entries/frame (%.2f Mpx), common prefix %.1f entries "
			    "(%.2f Mpx), L>=8 in %u, L min %u max %u, base-free %u; stale-ref %u draws in %u frames; unknown %u draws, "
			    "untracked %u calls (last %s), overflow %u@NL@", m->frames, (double)m->entries_sum / f,
			    (double)m->area_sum / f / 1e6, (double)m->prefix_sum / f, (double)m->prefix_area_sum / f / 1e6,
			    m->long_prefix, m->lmin, m->lmax, m->base_free_n, m->stale, m->stale_frames, m->unknown, m->untracked,
			    m->untracked != 0 ? eagl_slot_name(m->last_other) : "-", m->overflow);
		}
		m->said = now;
		m->frames = m->entries_sum = m->prefix_sum = m->long_prefix = m->lmax = m->base_free_n = 0;
		m->stale = m->stale_frames = m->unknown = m->untracked = m->overflow = 0;
		m->area_sum = m->prefix_area_sum = 0;
		m->lmin = ~0u;
	}
}

/* ---- (patch_memo.py) what the entries tell it -------------------------------------------------------- */

static void
memo_other(struct eagl *e, unsigned offset)
{
	struct memo *m = memo_get(e);

	if (m != NULL) {
		m->untracked++;
		m->last_other = offset;
	}
}

static void
memo_cap(struct eagl *e, GLenum cap, int on)
{
	struct memo *m = memo_get(e);
	unsigned bit;

	if (m == NULL) {
		return;
	}
	switch (cap) {
	case 0x0be2: bit = 0; break;    /* blend */
	case 0x0c11: bit = 1; break;    /* scissor */
	case 0x0b90: bit = 2; break;    /* stencil */
	case 0x0b71: bit = 3; break;    /* depth */
	case 0x0b44: bit = 4; break;    /* cull face */
	case 0x0bd0: bit = 5; break;    /* dither */
	case 0x0bc0: bit = 6; break;    /* alpha test */
	case 0x8037: bit = 7; break;    /* polygon offset fill */
	case 0x809e: bit = 8; break;    /* sample alpha to coverage */
	case 0x80a0: bit = 9; break;    /* sample coverage */
	case 0x0bf2: bit = 10; break;   /* colour logic op */
	case 0x8c89: bit = 11; break;   /* rasterizer discard */
	case 0x8d69: bit = 12; break;   /* primitive restart */
	default:
		for (unsigned i = 0; i < 8; i++) {
			if (m->cap_other[i] == cap || m->cap_other[i] == 0) {
				m->cap_other[i] = cap;
				m->cap_other_on[i] = (uint8_t)(on != 0);
				return;
			}
		}
		m->untracked++;
		m->last_other = on ? 0x248 : 0x200;
		return;
	}
	m->caps = on ? m->caps | 1u << bit : m->caps & ~(1u << bit);
}

static void
memo_set(struct eagl *e, unsigned slot, uint64_t a, uint64_t b, uint64_t c, uint64_t d)
{
	struct memo *m = memo_get(e);

	if (m != NULL && slot < MEMO_SLOTS) {
		m->slot[slot] = memo_mix(memo_mix(memo_mix(memo_mix(slot + 1, a), b), c), d);
	}
}

/* glStencil*Separate: GL_FRONT 0x404, GL_BACK 0x405, both 0x408 */
static void
memo_face(struct eagl *e, unsigned front, GLenum face, uint64_t a, uint64_t b, uint64_t c)
{
	if (face != 0x405) {
		memo_set(e, front, a, b, c, 0);
	}
	if (face != 0x404) {
		memo_set(e, front + 1, a, b, c, 0);
	}
}

static void
memo_scissor(struct eagl *e, GLint x, GLint y, GLsizei w, GLsizei h)
{
	struct memo *m = memo_get(e);

	if (m != NULL) {
		m->scissor[0] = x;
		m->scissor[1] = y;
		m->scissor[2] = w;
		m->scissor[3] = h;
		memo_set(e, MEMO_SCISSOR, (uint32_t)x, (uint32_t)y, (uint32_t)w, (uint32_t)h);
	}
}

static void
memo_colormask(struct eagl *e, GLboolean r, GLboolean g, GLboolean b, GLboolean a)
{
	struct memo *m = memo_get(e);

	if (m != NULL) {
		m->cmask = (r != 0) | (g != 0) << 1 | (b != 0) << 2 | (unsigned)(a != 0) << 3;
		memo_set(e, MEMO_COLORMASK, m->cmask, 0, 0, 0);
	}
}

static void
memo_attrib(struct eagl *e, GLuint index, int on)
{
	struct memo *m = memo_get(e);

	if (m == NULL) {
		return;
	}
	if (index >= 8) {
		m->untracked++;
		m->last_other = on ? 0x1008 : 0x1010;
		return;
	}
	m->attr_on = on ? m->attr_on | 1u << index : m->attr_on & ~(1u << index);
}

static void
memo_attrib_norm(struct eagl *e, GLuint index, GLboolean normalized)
{
	struct memo *m = memo_get(e);

	if (m == NULL) {
		return;
	}
	if (index >= 8) {
		m->untracked++;
		m->last_other = 0x1000;
		return;
	}
	m->attr_norm[index] = normalized != 0;
}

/* glVertexAttrib*f(v): the value a disabled attrib has */
static void
memo_vattr(struct eagl *e, GLuint index, const GLfloat *v, unsigned n)
{
	struct memo *m = memo_get(e);
	GLfloat x[4] = { 0, 0, 0, 1 };

	if (m == NULL) {
		return;
	}
	if (index >= 8 || v == NULL || n > 4) {
		m->untracked++;
		return;
	}
	memcpy(x, v, n * sizeof(GLfloat));
	m->slot[MEMO_VATTR + index] = memo_bytes(MEMO_VATTR + index + 1, x, sizeof(x));
}

static void
memo_uniform(struct eagl *e, GLint location, const void *values, size_t bytes, unsigned kind)
{
	struct memo *m = memo_get(e);
	GLuint p = e != NULL ? e->program : 0;
	uint64_t v;

	if (m == NULL || location < 0 || p == 0 || p >= MEMO_PROGRAMS) {
		return;                         /* (-1: GL ignores it; a program past the table matches nothing anyway) */
	}
	if (location >= MEMO_LOCATIONS || values == NULL || bytes > 4096) {
		m->ubad[p] = 1;
		return;
	}
	v = memo_bytes(memo_mix(kind, (uint64_t)location), values, bytes);
	m->uhash[p] ^= m->uent[p][location] ^ v;
	m->uent[p][location] = v;
}

/* glLinkProgram (its uniforms start over) and glDeleteProgram (the name may come back) */
static void
memo_program(struct eagl *e, GLuint program)
{
	struct memo *m = memo_get(e);

	if (m != NULL && program < MEMO_PROGRAMS) {
		memset(m->uent[program], 0, sizeof(m->uent[program]));
		m->uhash[program] = 0;
		m->ubad[program] = 0;
		m->pgen[program] = memo_unique(m);
	}
}

static void
memo_buffer(struct eagl *e, GLenum target, GLuint buffer)
{
	struct memo *m = memo_get(e);
	unsigned bit = target == 0x8892 ? 1 : target == 0x8893 ? 2 : target == 0x88ec ? 4 : 0;

	if (m != NULL && bit != 0) {
		m->buffers = buffer != 0 ? m->buffers | bit : m->buffers & ~bit;
	}
}

static void
memo_pixelstore(struct eagl *e, GLenum pname, GLint value)
{
	struct memo *m = memo_get(e);

	if (m != NULL && pname >= 0x0cf2 && pname <= 0x0cf5) {
		m->unpack[pname - 0x0cf2] = value;      /* row length, skip rows, skip pixels, alignment */
	}
}

static void
memo_texparam(struct eagl *e, GLenum target, GLenum pname, uint32_t bits)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;
	int i = pname >= 0x2800 && pname <= 0x2803 ? (int)(pname - 0x2800) : pname == 0x813c ? 4 : pname == 0x813d ? 5 :
	    pname == 0x84fe ? 6 : 7;

	if (m == NULL || (t = memo_bound(m, e, target, 0x988)) == NULL) {
		return;
	}
	t->par[i] = (uint16_t)(i == 7 ? memo_mix(pname, bits) : bits);
}

static void
memo_mipmap(struct eagl *e, GLenum target)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;

	if (m != NULL && (t = memo_bound(m, e, target, 0x1550)) != NULL) {
		t->ctid = memo_mix(memo_ctid(m, t), 0x313a9u);
	}
}

static void
memo_teximage(struct eagl *e, GLenum target, GLint level, GLint internal, GLsizei width, GLsizei height, GLenum format,
    GLenum type, const void *pixels)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;
	uint64_t h;

	if (m == NULL || (t = memo_bound(m, e, target, 0x970)) == NULL) {
		return;
	}
	h = memo_mix(memo_mix(0xf2e5u, ((uint64_t)(uint32_t)width << 32) | (uint32_t)height),
	    ((uint64_t)(uint32_t)internal << 32) ^ ((uint64_t)format << 16) ^ type);
	if (level == 0) {
		t->w = (uint16_t)(width > 0 && width < 65536 ? width : 0);
		t->h = (uint16_t)(height > 0 && height < 65536 ? height : 0);
		/* new storage: no pixels = zeros (patch_zero.py), a function of the size alone */
		t->ctid = pixels == NULL && !(m->buffers & 4) ? h : memo_mix(h, memo_pixels(m, width, height, format, type, pixels));
	} else {
		t->ctid = memo_mix(memo_ctid(m, t), memo_mix(memo_mix(h, (uint64_t)level),
		    memo_pixels(m, width, height, format, type, pixels)));
	}
}

static void
memo_texsub(struct eagl *e, GLenum target, GLint level, GLint x, GLint y, GLsizei width, GLsizei height, GLenum format,
    GLenum type, const void *pixels)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;
	uint64_t h;

	if (m == NULL || (t = memo_bound(m, e, target, 0x9a0)) == NULL) {
		return;
	}
	h = memo_mix(memo_mix(memo_mix(0x5abu, (uint64_t)level), ((uint64_t)(uint32_t)x << 32) | (uint32_t)y),
	    ((uint64_t)format << 32) | type);
	t->ctid = memo_mix(memo_ctid(m, t), memo_mix(h, memo_pixels(m, width, height, format, type, pixels)));
}

static void
memo_compressed(struct eagl *e, GLenum target, GLint level, GLenum internal, GLsizei width, GLsizei height, GLsizei size,
    const void *data)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;
	uint64_t h;

	if (m == NULL || (t = memo_bound(m, e, target, 0xbe8)) == NULL) {
		return;
	}
	h = memo_mix(memo_mix(0xc0e5u, internal), ((uint64_t)(uint32_t)width << 32) | (uint32_t)height);
	h = data != NULL && !(m->buffers & 4) && size > 0 && size <= (16 << 20) ? memo_bytes(h, data, (size_t)size) :
	    memo_mix(h, memo_unique(m));
	if (level == 0) {
		t->w = (uint16_t)(width > 0 && width < 65536 ? width : 0);
		t->h = (uint16_t)(height > 0 && height < 65536 ? height : 0);
		t->ctid = h;
	} else {
		t->ctid = memo_mix(memo_ctid(m, t), memo_mix(h, (uint64_t)level));
	}
}

/* glCopyTexSubImage2D (whole: glCopyTexImage2D, x0 its internal format): from what is drawn into */
static void
memo_copy(struct eagl *e, GLenum target, GLint level, bool whole, GLint x0, GLint y0, GLint x, GLint y, GLsizei width,
    GLsizei height)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t, *from;
	uint64_t h;

	if (m == NULL || (t = memo_bound(m, e, target, whole ? 0 : 0x1c8)) == NULL) {
		return;
	}
	from = e->framebuffer != 0 && e->colour != 0 ? memo_tex(m, e->colour) : NULL;
	memo_sampled(m, from);
	h = memo_mix(memo_mix(whole ? 0xc0b1u : 0xc0b2u, (uint64_t)level), ((uint64_t)(uint32_t)x0 << 32) | (uint32_t)y0);
	h = memo_mix(memo_mix(h, ((uint64_t)(uint32_t)x << 32) | (uint32_t)y), ((uint64_t)(uint32_t)width << 32) | (uint32_t)height);
	h = memo_mix(h, memo_ctid(m, from));
	if (whole && level == 0) {
		t->w = (uint16_t)(width > 0 && width < 65536 ? width : 0);
		t->h = (uint16_t)(height > 0 && height < 65536 ? height : 0);
		t->ctid = h;
	} else {
		t->ctid = memo_mix(memo_ctid(m, t), h);
	}
}

/* an IOSurface texture filled again (surface_to_texture) */
static void
memo_tex_changed(struct eagl *e, GLuint texture)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;

	if (m != NULL && (t = memo_tex(m, texture)) != NULL) {
		t->ctid = memo_unique(m);
	}
}

static void
memo_tex_delete(struct eagl *e, GLuint texture)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;

	if (m != NULL && texture != 0 && (t = memo_tex(m, texture)) != NULL) {
		memset(t, 0, sizeof(*t));
		t->used = 2;
	}
}

/* -texImageIOSurface / -attachImage: the texture is an IOSurface's now */
static void
memo_surface(struct eagl *e, GLuint texture, bool shared, GLsizei width, GLsizei height)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;

	if (m != NULL && (t = memo_tex(m, texture)) != NULL) {
		t->ctid = memo_unique(m);
		t->shared = shared;
		t->w = (uint16_t)(width > 0 && width < 65536 ? width : 0);
		t->h = (uint16_t)(height > 0 && height < 65536 ? height : 0);
	}
}
'''.replace('@NL@', NL)
assert chr(92) + 'n' not in MEMO.replace(NL, '')    # (the only backslash-n are the two say() line ends)
sub('''static uint8_t function_given[90];
''', '''static uint8_t function_given[90];
''' + MEMO)

# ---- the hooks in the entries written by hand --------------------------------------------------------
sub('''	image->seed = seed_before;      /* lavender: a change during the copy shows as a seed that moved */
''', '''	image->seed = seed_before;      /* lavender: a change during the copy shows as a seed that moved */
	if (memo_on) {
		memo_tex_changed(e, image->texture);    /* lavender: patch_memo.py */
	}
''')
sub('''	clear_now(e);
	before = now_us();
''', '''	clear_now(e);
	if (memo_on) {
		memo_present(e);                /* lavender: patch_memo.py - a display frame's end */
	}
	before = now_us();
''')
sub('''	EAGL_ENTER(e, 0x58);
	drawing(e);
	e->clears++;
''', '''	EAGL_ENTER(e, 0x58);
	drawing(e);
	e->clears++;
	if (memo_on) {
		memo_clear(e, mask);            /* lavender: patch_memo.py */
	}
''')
sub('''	e->matrix = value;
	glUniformMatrix4fv(location, count, transpose, value);
''', '''	if (memo_on) {
		memo_uniform(e, location, value, count >= 0 ? (size_t)count * 64 : (size_t)-1, 19 + (transpose ? 256 : 0));
	}
	e->matrix = value;
	glUniformMatrix4fv(location, count, transpose, value);
''')
sub('''	glVertexAttribPointer(index, size, type, normalized, stride, pointer);
	EAGL_LEAVE(e, 0x1000);
''', '''	if (memo_on) {
		memo_attrib_norm(e, index, normalized);         /* lavender: patch_memo.py */
	}
	glVertexAttribPointer(index, size, type, normalized, stride, pointer);
	EAGL_LEAVE(e, 0x1000);
''')
sub('''	EAGL_ENTER(e, 0x210);
	drawing(e);
	count_spans(e, mode, count);
''', '''	EAGL_ENTER(e, 0x210);
	drawing(e);
	count_spans(e, mode, count);
	if (memo_on) {
		memo_draw(e, mode, first, count, 0, NULL);      /* lavender: patch_memo.py */
	}
''')
sub('''	EAGL_ENTER(e, 0x220);
	drawing(e);
	count_spans(e, mode, count);
''', '''	EAGL_ENTER(e, 0x220);
	drawing(e);
	count_spans(e, mode, count);
	if (memo_on) {
		memo_draw(e, mode, 0, count, type, indices);    /* lavender: patch_memo.py */
	}
''')
sub('''		group_forget(e, textures[i]);
		if (textures[i] == e->colour) {
''', '''		group_forget(e, textures[i]);
		if (memo_on) {
			memo_tex_delete(e, textures[i]);        /* lavender: patch_memo.py (after canvas_drop) */
		}
		if (textures[i] == e->colour) {
''')
sub('''	if (zero_on && pixels == NULL && target == GL_TEXTURE_2D && level == 0) {
''', '''	if (memo_on) {
		memo_teximage(e, target, level, internal, width, height, format, type, pixels);        /* lavender: patch_memo.py */
	}
	if (zero_on && pixels == NULL && target == GL_TEXTURE_2D && level == 0) {
''')
sub('''	glTexSubImage2D(target, level, x, y, width, height, format, type, pixels);
	EAGL_LEAVE(e, 0x9a0);
''', '''	if (memo_on) {
		memo_texsub(e, target, level, x, y, width, height, format, type, pixels);      /* lavender: patch_memo.py */
	}
	glTexSubImage2D(target, level, x, y, width, height, format, type, pixels);
	EAGL_LEAVE(e, 0x9a0);
''')
sub('''	glCopyTexSubImage2D(target, level, x0, y0, x, y, width, height);
	EAGL_LEAVE(e, 0x1c8);
''', '''	if (memo_on) {
		memo_copy(e, target, level, false, x0, y0, x, y, width, height);       /* lavender: patch_memo.py */
	}
	glCopyTexSubImage2D(target, level, x0, y0, x, y, width, height);
	EAGL_LEAVE(e, 0x1c8);
''')
sub('''	glCompressedTexImage2D(target, level, internal, width, height, border, size, data);
''', '''	if (memo_on) {
		memo_compressed(e, target, level, internal, width, height, size, data);        /* lavender: patch_memo.py */
	}
	glCompressedTexImage2D(target, level, internal, width, height, border, size, data);
''')
sub('''	EAGL_ENTER(e, 0x12c0);
	glLinkProgram(program);
''', '''	EAGL_ENTER(e, 0x12c0);
	glLinkProgram(program);
	if (memo_on) {
		memo_program(e, program);       /* lavender: patch_memo.py */
	}
''')
sub('''	if (glIsProgram(name)) {
		glDeleteProgram(name);
''', '''	if (memo_on) {
		memo_program(e, name);          /* lavender: patch_memo.py */
	}
	if (glIsProgram(name)) {
		glDeleteProgram(name);
''')
sub('''	e->attaching += now_us() - began;
	eagl_leave(e, 0x970);
	return YES;
}

/* (the "image" is the target''', '''	e->attaching += now_us() - began;
	if (memo_on) {
		memo_surface(e, image->texture, image->shared, image->width, image->height);   /* lavender: patch_memo.py */
	}
	eagl_leave(e, 0x970);
	return YES;
}

/* (the "image" is the target''')
sub('''	if (attached++ < 24) {
''', '''	if (memo_on) {
		memo_surface(e, image->texture, false, image->width, image->height);    /* lavender: patch_memo.py */
	}
	if (attached++ < 24) {
''')
sub('''		redwood_gl_destroy(e->gl);
		free(e);
''', '''		redwood_gl_destroy(e->gl);
		free(e->memo);                  /* lavender: patch_memo.py */
		free(e);
''')

# ---- the hooks in the generated entries (mkeagl.py), defined before eagl_gen.h's table -----------------
sub('''#undef glBindTexture                    /* lavender: patch_canvas.py */
''', '''/*
 * lavender (patch_memo.py): mkeagl.py puts EAGL_HOOK_<name>(context, arguments) ahead of the library's call
 * in every generated entry (none for glGet*, glIs*, glGen*), or EAGL_HOOK_OTHER(context, offset) where
 * there is no such macro: a call that changes what this does not follow (counted, "untracked").
 */
#define MEMO_SET(e_, s_, a_, b_, c_, d_)        do { if (memo_on) memo_set((e_), (s_), (uint64_t)(a_), (uint64_t)(b_), \\
                                                    (uint64_t)(c_), (uint64_t)(d_)); } while (0)
#define MEMO_FACE(e_, s_, f_, a_, b_, c_)       do { if (memo_on) memo_face((e_), (s_), (f_), (uint64_t)(a_), (uint64_t)(b_), \\
                                                    (uint64_t)(c_)); } while (0)
#define MEMO_UNI(e_, l_, v_, n_, k_)            do { if (memo_on) memo_uniform((e_), (l_), (v_), (n_), (k_)); } while (0)
#define MEMO_UNIV(e_, l_, n_, v_, b_, k_)       MEMO_UNI((e_), (l_), (v_), (n_) >= 0 ? (size_t)(n_) * (b_) : (size_t)-1, (k_))
#define MEMO_VATTR_(e_, i_, v_, n_)             do { if (memo_on) memo_vattr((e_), (i_), (v_), (n_)); } while (0)
#define EAGL_HOOK_OTHER(e_, o_)                 do { if (memo_on) memo_other((e_), (o_)); } while (0)
#define EAGL_HOOK_glEnable(e_, c_)              do { if (memo_on) memo_cap((e_), (c_), 1); } while (0)
#define EAGL_HOOK_glDisable(e_, c_)             do { if (memo_on) memo_cap((e_), (c_), 0); } while (0)
#define EAGL_HOOK_glBlendFunc(e_, s_, d_)       MEMO_SET((e_), MEMO_BLENDFUNC, (s_), (d_), (s_), (d_))
#define EAGL_HOOK_glBlendFuncSeparate(e_, s_, d_, sa_, da_)     MEMO_SET((e_), MEMO_BLENDFUNC, (s_), (d_), (sa_), (da_))
#define EAGL_HOOK_glBlendEquation(e_, m_)       MEMO_SET((e_), MEMO_BLENDEQ, (m_), (m_), 0, 0)
#define EAGL_HOOK_glBlendEquationSeparate(e_, m_, a_)   MEMO_SET((e_), MEMO_BLENDEQ, (m_), (a_), 0, 0)
#define EAGL_HOOK_glBlendColor(e_, r_, g_, b_, a_)      MEMO_SET((e_), MEMO_BLENDCOLOR, memo_f(r_), memo_f(g_), memo_f(b_), memo_f(a_))
#define EAGL_HOOK_glColorMask(e_, r_, g_, b_, a_)       do { if (memo_on) memo_colormask((e_), (r_), (g_), (b_), (a_)); } while (0)
#define EAGL_HOOK_glScissor(e_, x_, y_, w_, h_)         do { if (memo_on) memo_scissor((e_), (x_), (y_), (w_), (h_)); } while (0)
#define EAGL_HOOK_glViewport(e_, x_, y_, w_, h_)        MEMO_SET((e_), MEMO_VIEWPORT, (uint32_t)(x_), (uint32_t)(y_), (uint32_t)(w_), (uint32_t)(h_))
#define EAGL_HOOK_glDepthFunc(e_, f_)           MEMO_SET((e_), MEMO_DEPTHFUNC, (f_), 0, 0, 0)
#define EAGL_HOOK_glDepthMask(e_, f_)           MEMO_SET((e_), MEMO_DEPTHMASK, (f_), 0, 0, 0)
#define EAGL_HOOK_glDepthRangef(e_, n_, f_)     MEMO_SET((e_), MEMO_DEPTHRANGE, memo_f(n_), memo_f(f_), 0, 0)
#define EAGL_HOOK_glStencilFunc(e_, f_, r_, m_) MEMO_FACE((e_), MEMO_STENCILFUNC, 0x408, (f_), (uint32_t)(r_), (m_))
#define EAGL_HOOK_glStencilFuncSeparate(e_, s_, f_, r_, m_)     MEMO_FACE((e_), MEMO_STENCILFUNC, (s_), (f_), (uint32_t)(r_), (m_))
#define EAGL_HOOK_glStencilOp(e_, a_, b_, c_)   MEMO_FACE((e_), MEMO_STENCILOP, 0x408, (a_), (b_), (c_))
#define EAGL_HOOK_glStencilOpSeparate(e_, s_, a_, b_, c_)       MEMO_FACE((e_), MEMO_STENCILOP, (s_), (a_), (b_), (c_))
#define EAGL_HOOK_glStencilMask(e_, m_)         MEMO_FACE((e_), MEMO_STENCILMASK, 0x408, (m_), 0, 0)
#define EAGL_HOOK_glStencilMaskSeparate(e_, s_, m_)     MEMO_FACE((e_), MEMO_STENCILMASK, (s_), (m_), 0, 0)
#define EAGL_HOOK_glCullFace(e_, m_)            MEMO_SET((e_), MEMO_CULLFACE, (m_), 0, 0, 0)
#define EAGL_HOOK_glFrontFace(e_, m_)           MEMO_SET((e_), MEMO_FRONTFACE, (m_), 0, 0, 0)
#define EAGL_HOOK_glAlphaFunc(e_, f_, r_)       MEMO_SET((e_), MEMO_ALPHAFUNC, (f_), memo_f(r_), 0, 0)
#define EAGL_HOOK_glLineWidth(e_, w_)           MEMO_SET((e_), MEMO_LINEWIDTH, memo_f(w_), 0, 0, 0)
#define EAGL_HOOK_glPolygonOffset(e_, f_, u_)   MEMO_SET((e_), MEMO_POLYOFFSET, memo_f(f_), memo_f(u_), 0, 0)
#define EAGL_HOOK_glSampleCoverage(e_, v_, i_)  MEMO_SET((e_), MEMO_SAMPLECOVERAGE, memo_f(v_), (i_), 0, 0)
#define EAGL_HOOK_glClearColor(e_, r_, g_, b_, a_)      MEMO_SET((e_), MEMO_CLEARCOLOR, memo_f(r_), memo_f(g_), memo_f(b_), memo_f(a_))
#define EAGL_HOOK_glClearStencil(e_, s_)        MEMO_SET((e_), MEMO_CLEARSTENCIL, (uint32_t)(s_), 0, 0, 0)
#define EAGL_HOOK_glClearDepthf(e_, d_)         MEMO_SET((e_), MEMO_CLEARDEPTH, memo_f(d_), 0, 0, 0)
#define EAGL_HOOK_glEnableVertexAttribArray(e_, i_)     do { if (memo_on) memo_attrib((e_), (i_), 1); } while (0)
#define EAGL_HOOK_glDisableVertexAttribArray(e_, i_)    do { if (memo_on) memo_attrib((e_), (i_), 0); } while (0)
#define EAGL_HOOK_glVertexAttrib1f(e_, i_, x_)          MEMO_VATTR_((e_), (i_), ((const GLfloat[]){ (x_) }), 1)
#define EAGL_HOOK_glVertexAttrib2f(e_, i_, x_, y_)      MEMO_VATTR_((e_), (i_), ((const GLfloat[]){ (x_), (y_) }), 2)
#define EAGL_HOOK_glVertexAttrib3f(e_, i_, x_, y_, z_)  MEMO_VATTR_((e_), (i_), ((const GLfloat[]){ (x_), (y_), (z_) }), 3)
#define EAGL_HOOK_glVertexAttrib4f(e_, i_, x_, y_, z_, w_)      MEMO_VATTR_((e_), (i_), ((const GLfloat[]){ (x_), (y_), (z_), (w_) }), 4)
#define EAGL_HOOK_glVertexAttrib1fv(e_, i_, v_) MEMO_VATTR_((e_), (i_), (v_), 1)
#define EAGL_HOOK_glVertexAttrib2fv(e_, i_, v_) MEMO_VATTR_((e_), (i_), (v_), 2)
#define EAGL_HOOK_glVertexAttrib3fv(e_, i_, v_) MEMO_VATTR_((e_), (i_), (v_), 3)
#define EAGL_HOOK_glVertexAttrib4fv(e_, i_, v_) MEMO_VATTR_((e_), (i_), (v_), 4)
#define EAGL_HOOK_glUniform1f(e_, l_, a_)               MEMO_UNI((e_), (l_), ((const GLfloat[]){ (a_) }), 4, 1)
#define EAGL_HOOK_glUniform2f(e_, l_, a_, b_)           MEMO_UNI((e_), (l_), ((const GLfloat[]){ (a_), (b_) }), 8, 2)
#define EAGL_HOOK_glUniform3f(e_, l_, a_, b_, c_)       MEMO_UNI((e_), (l_), ((const GLfloat[]){ (a_), (b_), (c_) }), 12, 3)
#define EAGL_HOOK_glUniform4f(e_, l_, a_, b_, c_, d_)   MEMO_UNI((e_), (l_), ((const GLfloat[]){ (a_), (b_), (c_), (d_) }), 16, 4)
#define EAGL_HOOK_glUniform1i(e_, l_, a_)               MEMO_UNI((e_), (l_), ((const GLint[]){ (a_) }), 4, 5)
#define EAGL_HOOK_glUniform2i(e_, l_, a_, b_)           MEMO_UNI((e_), (l_), ((const GLint[]){ (a_), (b_) }), 8, 6)
#define EAGL_HOOK_glUniform3i(e_, l_, a_, b_, c_)       MEMO_UNI((e_), (l_), ((const GLint[]){ (a_), (b_), (c_) }), 12, 7)
#define EAGL_HOOK_glUniform4i(e_, l_, a_, b_, c_, d_)   MEMO_UNI((e_), (l_), ((const GLint[]){ (a_), (b_), (c_), (d_) }), 16, 8)
#define EAGL_HOOK_glUniform1fv(e_, l_, n_, v_)  MEMO_UNIV((e_), (l_), (n_), (v_), 4, 9)
#define EAGL_HOOK_glUniform2fv(e_, l_, n_, v_)  MEMO_UNIV((e_), (l_), (n_), (v_), 8, 10)
#define EAGL_HOOK_glUniform3fv(e_, l_, n_, v_)  MEMO_UNIV((e_), (l_), (n_), (v_), 12, 11)
#define EAGL_HOOK_glUniform4fv(e_, l_, n_, v_)  MEMO_UNIV((e_), (l_), (n_), (v_), 16, 12)
#define EAGL_HOOK_glUniform1iv(e_, l_, n_, v_)  MEMO_UNIV((e_), (l_), (n_), (v_), 4, 13)
#define EAGL_HOOK_glUniform2iv(e_, l_, n_, v_)  MEMO_UNIV((e_), (l_), (n_), (v_), 8, 14)
#define EAGL_HOOK_glUniform3iv(e_, l_, n_, v_)  MEMO_UNIV((e_), (l_), (n_), (v_), 12, 15)
#define EAGL_HOOK_glUniform4iv(e_, l_, n_, v_)  MEMO_UNIV((e_), (l_), (n_), (v_), 16, 16)
#define EAGL_HOOK_glUniformMatrix2fv(e_, l_, n_, t_, v_)        MEMO_UNIV((e_), (l_), (n_), (v_), 16, 17 + ((t_) ? 256 : 0))
#define EAGL_HOOK_glUniformMatrix3fv(e_, l_, n_, t_, v_)        MEMO_UNIV((e_), (l_), (n_), (v_), 36, 18 + ((t_) ? 256 : 0))
#define EAGL_HOOK_glTexParameteri(e_, t_, p_, v_)       do { if (memo_on) memo_texparam((e_), (t_), (p_), (uint32_t)(v_)); } while (0)
#define EAGL_HOOK_glTexParameterf(e_, t_, p_, v_)       do { if (memo_on) memo_texparam((e_), (t_), (p_), memo_fparam((p_), (v_))); } while (0)
#define EAGL_HOOK_glTexParameteriv(e_, t_, p_, v_)      do { if (memo_on) memo_texparam((e_), (t_), (p_), \\
                                                            (v_) != NULL ? (uint32_t)(v_)[0] : 0); } while (0)
#define EAGL_HOOK_glTexParameterfv(e_, t_, p_, v_)      do { if (memo_on) memo_texparam((e_), (t_), (p_), \\
                                                            (v_) != NULL ? memo_fparam((p_), (v_)[0]) : 0); } while (0)
#define EAGL_HOOK_glGenerateMipmap(e_, t_)      do { if (memo_on) memo_mipmap((e_), (t_)); } while (0)
#define EAGL_HOOK_glCopyTexImage2D(e_, t_, l_, i_, x_, y_, w_, h_, b_)  do { if (memo_on) memo_copy((e_), (t_), (l_), true, \\
                                                            (GLint)(i_), (b_), (x_), (y_), (w_), (h_)); } while (0)
#define EAGL_HOOK_glBindBuffer(e_, t_, b_)      do { if (memo_on) memo_buffer((e_), (t_), (b_)); } while (0)
#define EAGL_HOOK_glPixelStorei(e_, p_, v_)     do { if (memo_on) memo_pixelstore((e_), (p_), (v_)); } while (0)
/* (no effect on what a draw leaves) */
#define EAGL_HOOK_glHint(...)                   ((void)0)
#define EAGL_HOOK_glCreateProgram(...)          ((void)0)
#define EAGL_HOOK_glAttachShader(...)           ((void)0)
#define EAGL_HOOK_glDetachShader(...)           ((void)0)
#define EAGL_HOOK_glBindAttribLocation(...)     ((void)0)
#define EAGL_HOOK_glValidateProgram(...)        ((void)0)
#define EAGL_HOOK_glReleaseShaderCompiler(...)  ((void)0)
#define EAGL_HOOK_glFenceSync(...)              ((void)0)
#define EAGL_HOOK_glDeleteSync(...)             ((void)0)
#define EAGL_HOOK_glClientWaitSync(...)         ((void)0)
#define EAGL_HOOK_glWaitSync(...)               ((void)0)
#define EAGL_HOOK_glDeleteShader(...)           ((void)0)
#define EAGL_HOOK_glReadPixels(...)             ((void)0)
#define EAGL_HOOK_glDeleteBuffers(...)          ((void)0)

#undef glBindTexture                    /* lavender: patch_canvas.py */
''')

# ---- the boot-arg ------------------------------------------------------------------------------------
sub('''		pace_lines = strstr(arguments, "glpace=1") != NULL;     /* lavender: patch_pace.py */
''', '''		pace_lines = strstr(arguments, "glpace=1") != NULL;     /* lavender: patch_pace.py */
		memo_on = strstr(arguments, "glmemo=1") != NULL;        /* lavender: patch_memo.py */
		if (memo_on) {
			say("redwood-gl: glmemo=1: draw signatures and the display frames' common start, a line a second (nothing changes)''' + NL + '''");
		}
''')
open(path, 'w', newline='\n').write(s)
print('ok')
