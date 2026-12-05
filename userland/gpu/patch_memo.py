"""lavender: the start of a display frame that is the same draws as the frame before is not drawn again (eagl.c, glmemo)

On by default (glmemo=2); boot-arg glmemo=1 measures only, glmemo=0 turns everything off (every hook is one
test of a global int). Results on the phone (home page swipes, 2026-11-29):
  stage 1 (glmemo=1): ~65 canvas entries a frame, ~29 Mpx; common prefix 18.5 entries, 20.5 Mpx; L >= 8 in
    28 of 29 frames; base-free in all; ~1000 stale refs a frame (offscreen work in the prefix must run).
  stage 2 + copy-on-write (glmemo=2): home 30.5 -> 33.3 fps (3 boots), GPU busy ~83 -> ~70 %, ~3 cow copies
    a frame, early replays 0, unreplayable 0; tour clean (switcher, App Library blur, all apps), 0 hangs.
    backboardd's CPU is the limit now.


A GL trace of home-screen page swipes: every display frame begins with the same ~13 draws into the canvas
(the wallpaper: a 256x1 gradient over the screen, five big shape textures, one offscreen group composited
back), ~11.6 of ~32 Mpx a frame. Stage 2 skips that prefix and blits a copy of what it left. Stage 1, the
measurement (all modes but 0; glmemo=1 alone draws nothing differently), writes a line a second while display
frames are drawn:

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
    surface ID and seed in every signature that samples them (attached or shown: the GPU reads the memory,
    nothing refills it, so a changed surface breaks the chain and the cache is not used; whoever writes the
    memory moves the seed, eagl's own target_to_surface() included); delete forgets; parameters (filters,
    wraps, levels, anisotropy) beside it;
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

Stage 2, boot-arg glmemo=2 (measures as 1, and skips): only CANVAS draws/clears of the matched prefix are
left out; every offscreen draw and every state call runs as it would. The line gets
  ; skip K frames, E entries (M Mpx), captures C, cow W (Mpx copied), mismatches X, early replays Y (draw,
    upload, iosurface, param, program, delete, pool-full), R records replayed, unreplayable U, fallbacks F,
    invalidations I
  - capture: after a frame whose L >= 4 (vs the one before), base-free, with entries 1..P "replayable"
    (a program of CoreAnimation's, not a vibrant group's, client arrays, uniforms known, viewport known),
    P = that L: in the next frame, when entry P's chain equals the last frame's, right after entry P is
    drawn (at the next hook or the frame's end) the canvas is copied by the GPU (canvas_blit()) into a
    cache texture of its size; its chain[1..P] is kept;
  - skip (the frames after): entries 1..P-1 whose chain equals the cache's are not drawn but recorded
    (state, program + its uniform values, textures per unit + content ids + parameters, copies of the
    vertex bytes and of the indices rebased to 0); at entry P the cache is blitted over the canvas
    (colour mask opened for it) and the records dropped; K, E, M count those frames;
  - a mismatch at entry k (or the frame ends inside the prefix, or a record does not fit: "fallback"):
    records 1..k-1 are drawn in order through the library, each with its state set and everything it
    touched put back (slots, enables, program, uniforms of that program, bindings and parameters per unit,
    active unit, attrib pointers/enables, framebuffer when it is not the canvas), then entry k is drawn
    as usual; R counts the records drawn;
  - copy-on-write: a texture a pending record samples (pend stamp) about to be drawn/cleared into, uploaded
    to, copied into, mipmapped, made flat (group_flatten()) or deleted is first copied by the GPU
    (canvas_blit()) into a side texture (a pool of 4, 32 MB at most, kept across frames; same size and
    glTexImage2D format); those records then sample the copy (by name and content id) when drawn; skipping
    goes on. Not for the canvas, a texture not made by glTexImage2D here, or a mipmapped one;
  - early replays: when no copy can be made (above, or the pool full), or before an IOSurface refill or
    attach (surface_to_texture, texImageIOSurface, attachImage), a base/max level or anisotropy change, a
    relink/delete of a program a record uses, a uniform location it did not have - the records are drawn as
    on a mismatch, skipping ends for the frame, then that call proceeds (counted by cause; filter and wrap
    changes need nothing: the replay sets them). U (a record whose textures' content id, level
    parameters, program link or uniform set changed anyway) is an assertion and should stay 0; if not, it
    is drawn anyway and skipping pauses for 60 display frames. A shown IOSurface's seed is not part of
    that check: its memory is read when drawn, whenever that is;
  - the cache is dropped (I) after two frames in a row that do not match its P entries, a canvas size change, an internal
    overflow, or its texture deleted; captured again as above. A failed capture blit (a GL error) turns
    skipping off for good (a line says so).
Memory with glmemo=2: + uniform values, 256 records, a 2 MB arena for vertex/index copies.

Put off (boot-arg glmemolazy=0: off; 2026-12-05). The cached start of a home-screen frame holds a group of the
wallpaper that CoreAnimation draws into a texture of its own first (1082x1226: a clear and two blended
pictures, ~3.9 Mpx) and lays over the canvas - an entry left out. The texture is cleared and used for
something else later in the frame, so that group was drawn for nobody. Now, while the frame matches the cache,
a draw or clear into such a texture (made here with glTexImage2D, not an IOSurface's; a program of
CoreAnimation's, client arrays, no depth/stencil test, not reading what it draws into) is recorded like a
canvas entry, with the texture it goes into, and not made:
  - if the frame stops matching (or anything else draws the records), all records are drawn in the order they
    came, each into its texture (through a framebuffer of ours);
  - at entry P the canvas records go, the others wait: when one of their textures is cleared whole (the clear
    really made: eagl puts clears off and drops one a blur reads through), made anew or deleted, what was put
    off for it before that is dropped unless a record that stays samples it in between (memo_prune());
  - a draw that is made and samples such a texture, any other write into it, a copy or read from it, a call
    this does not follow, and the frame's end draw all that is still waiting first.
The line gets "; put off N (M Mpx), never drawn N (M Mpx), drawn late N".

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
static int memo_on = 2;                 /* lavender: skip the cached start of display frames; boot-arg glmemo=1: measure only, 0: off (patch_memo.py) */
static int memo_lazy = 1;               /* ... and put off what that start draws into CoreAnimation's own textures; boot-arg glmemolazy=0: off */
struct memo;
enum {                                  /* (patch_memo.py) the state followed, a hash of the last call each */
	MEMO_BLENDFUNC, MEMO_BLENDEQ, MEMO_BLENDCOLOR, MEMO_COLORMASK, MEMO_VIEWPORT, MEMO_SCISSOR, MEMO_DEPTHFUNC,
	MEMO_DEPTHMASK, MEMO_DEPTHRANGE, MEMO_STENCILFUNC, MEMO_STENCILFUNC_BACK, MEMO_STENCILOP, MEMO_STENCILOP_BACK,
	MEMO_STENCILMASK, MEMO_STENCILMASK_BACK, MEMO_CULLFACE, MEMO_FRONTFACE, MEMO_ALPHAFUNC, MEMO_LINEWIDTH,
	MEMO_POLYOFFSET, MEMO_SAMPLECOVERAGE, MEMO_VATTR, MEMO_CLEARCOLOR = MEMO_VATTR + 8, MEMO_CLEARSTENCIL,
	MEMO_CLEARDEPTH, MEMO_SLOTS
};
static bool memo_draw(struct eagl *e, GLenum mode, GLint first, GLsizei count, GLenum type, const void *indices);
static bool memo_clear(struct eagl *e, GLbitfield mask);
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
enum { MEMO_W_NONE, MEMO_W_DRAW, MEMO_W_UPLOAD, MEMO_W_IOSURFACE, MEMO_W_PARAM, MEMO_W_PROGRAM, MEMO_W_DELETE, MEMO_W_POOL, MEMO_W_CAUSES };
static void memo_tex_writing(struct eagl *e, GLuint texture, int cause);
static void memo_cleared(struct eagl *e, GLuint texture);
static GLuint memo_clear_whole(struct eagl *e);
''')
sub('''	unsigned plain_said;
};
''', '''	unsigned plain_said;
	struct memo *memo;              /* lavender: glmemo=1 (patch_memo.py) */
	GLuint unclear_whole;           /* the glClear put off clears all of this texture (0: not so, or not known) */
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
#define MEMO_CAPS       13              /* the enables followed by bit (memo_cap()) */
#define MEMO_ARENA      (2u << 20)      /* glmemo=2: vertex, index and uniform copies of a frame's records */
#define MEMO_SIDES      4               /* copy-on-write: side textures for what pending records sample ... */
#define MEMO_SIDE_BYTES (32u << 20)     /* ... and their memory at most */
#define MEMO_PAUSE      60              /* display frames without skipping after a record that could not be replayed */

struct memo_tex {
	uint64_t ctid;                  /* what it holds (0: not known yet) */
	GLuint name;                    /* the name (canvas_map()ed) */
	uint32_t wframe;                /* the frame (memo->frame + 1) it was last drawn into in, offscreen, ... */
	uint32_t pend;                  /* (glmemo=2) the stamp (memo_now()) with which a record left out samples it */
	uint32_t lazy;                  /* ... and with which records put off are to be drawn into it */
	uint32_t lframe;                /* the frame (memo->frame + 1) in which a draw into it was put off */
	uint16_t par[8];                /* its parameters: mag, min, wrap s, wrap t, base, max level, anisotropy, last other */
	uint16_t w, h;                  /* level 0's size */
	GLenum ifmt, fmt, type;         /* ... and how glTexImage2D made it (ifmt 0: not known - no copy-on-write) */
	uint8_t widx;                   /* ... and its place in writes[] then */
	uint8_t shared;                 /* an IOSurface's own memory, shown: its seed is part of what it holds */
	uint8_t used;                   /* 0 free, 1 in use, 2 deleted */
};

struct memo_entry {
	uint64_t chain, area;
	bool ok;                        /* (glmemo=2) it could be recorded and drawn again */
};

/* (glmemo=2) a uniform's value; in a record's copy `loc` says where it goes */
struct memo_uval {
	uint16_t kind, bytes, cap, loc;
	uint8_t data[];
};

/*
 * (glmemo=2) a canvas draw or clear left out, to be drawn later if the frame stops matching the cache; or
 * (glmemolazy) one into a texture of CoreAnimation's own (`into`), put off until someone looks at that texture
 */
struct memo_rec {
	bool clear;
	bool whole;                     /* ... of all of what it goes into */
	GLuint into;                    /* 0: the canvas */
	uint32_t px;
	GLbitfield mask;
	GLuint program;
	uint64_t pgen;
	uint32_t uset, uni_off, uni_len;
	uint32_t caps;
	GLenum cap_other[8];
	uint8_t cap_other_on[8];
	uint32_t raw[MEMO_SLOTS][4];
	GLuint bound[8];
	uint64_t content[8];
	uint16_t par[8][8];
	unsigned attr_on;
	struct {
		GLint size;
		GLenum type;
		GLboolean norm;
		GLsizei stride;
		uint32_t off;
	} attr[8];
	GLenum mode, type;              /* type 0: glDrawArrays from 0 */
	GLsizei count;
	uint32_t idx_off;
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
	uint32_t raw[MEMO_SLOTS][4];    /* ... and its arguments (as 32 bits; GL's defaults to start with) */
	uint64_t raw_known;             /* (viewport and scissor have no default known here) */
	GLint scissor[4], unpack[4];    /* unpack: row length, skip rows, skip pixels, alignment */
	unsigned cmask, buffers, attr_on;
	uint8_t attr_norm[8];
	struct memo_entry entry[2][MEMO_CHAIN];         /* this frame's chain and the last one's */
	unsigned recorded[2], cur;
	unsigned entries;               /* this frame's canvas entries (past MEMO_CHAIN too) */
	unsigned ok_run;                /* ... of which so many in a row from the first are replayable */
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
	unsigned unknown, untracked, last_other, overflow, overflow_total, overflow_seen;
	/* glmemo=2 */
	struct memo_uval *(*uval)[MEMO_LOCATIONS];      /* [MEMO_PROGRAMS]: each uniform's value */
	uint32_t uset[MEMO_PROGRAMS];   /* ... the locations set since the link */
	uint32_t ppend[MEMO_PROGRAMS];  /* the frame in which a record left out uses the program */
	uint64_t cache_chain[MEMO_CHAIN];
	GLuint cache_tex, cap_src, skip_dst;
	GLsizei cache_w, cache_h, cache_tex_w, cache_tex_h;
	unsigned cache_p, cap_p, short_run, pause;
	bool disabled, cache_valid, cap_pending, skipping;
	struct memo_rec *recs;
	unsigned nrecs;
	unsigned nlazy;                 /* ... of which put off (into != 0) */
	uint32_t stamp;                 /* memo_now() */
	GLuint clear_whole;             /* memo_clear(): the clear just told of is of all of this texture (and is to be made) */
	unsigned sk_lazy, sk_lazy_never, sk_lazy_late;
	uint64_t sk_lazy_px, sk_lazy_never_px;
	uint8_t *arena;
	size_t arena_used;
	uint64_t sk_area;
	unsigned sk_frames, sk_entries, sk_captures, sk_mismatch, sk_replayed, sk_unreplayable, sk_fallback, sk_invalid;
	unsigned sk_early, sk_cause[MEMO_W_CAUSES], sk_cow;
	uint64_t sk_cow_px;
	struct {
		GLuint tex;
		GLsizei w, h;
		GLenum ifmt, fmt, type;
		bool busy;
	} side[MEMO_SIDES];
	struct {
		GLuint name;            /* a texture written while records sampled it ... */
		uint64_t ctid;          /* ... what it held then ... */
		GLuint side;            /* ... which this holds now */
	} cow[MEMO_SIDES];
	unsigned ncow;
};

/* what marks a texture or program as read (pend) or drawn into (lazy) by the records waiting now */
#define memo_now(m_)    ((m_)->stamp + 1u)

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
		struct memo *m = e->memo;
		static const struct {
			unsigned slot;
			uint32_t v[4];
		} defaults[] = {
			{ MEMO_BLENDFUNC, { 1, 0, 1, 0 } }, { MEMO_BLENDEQ, { 0x8006, 0x8006, 0, 0 } }, { MEMO_COLORMASK, { 15, 0, 0, 0 } },
			{ MEMO_DEPTHFUNC, { 0x201, 0, 0, 0 } }, { MEMO_DEPTHMASK, { 1, 0, 0, 0 } }, { MEMO_DEPTHRANGE, { 0, 0x3f800000, 0, 0 } },
			{ MEMO_STENCILFUNC, { 0x207, 0, ~0u, 0 } }, { MEMO_STENCILFUNC_BACK, { 0x207, 0, ~0u, 0 } },
			{ MEMO_STENCILOP, { 0x1e00, 0x1e00, 0x1e00, 0 } }, { MEMO_STENCILOP_BACK, { 0x1e00, 0x1e00, 0x1e00, 0 } },
			{ MEMO_STENCILMASK, { ~0u, 0, 0, 0 } }, { MEMO_STENCILMASK_BACK, { ~0u, 0, 0, 0 } }, { MEMO_CULLFACE, { 0x405, 0, 0, 0 } },
			{ MEMO_FRONTFACE, { 0x901, 0, 0, 0 } }, { MEMO_ALPHAFUNC, { 0x207, 0, 0, 0 } }, { MEMO_LINEWIDTH, { 0x3f800000, 0, 0, 0 } },
			{ MEMO_SAMPLECOVERAGE, { 0x3f800000, 0, 0, 0 } }, { MEMO_CLEARDEPTH, { 0x3f800000, 0, 0, 0 } },
		};

		m->caps = 1u << 5;                      /* (dither: on from the start) */
		m->cmask = 15;
		m->unpack[3] = 4;
		m->lmin = ~0u;
		for (unsigned i = 0; i < sizeof(defaults) / sizeof(defaults[0]); i++) {
			memcpy(m->raw[defaults[i].slot], defaults[i].v, sizeof(defaults[i].v));
		}
		for (unsigned i = 0; i < 8; i++) {
			m->raw[MEMO_VATTR + i][3] = 0x3f800000;         /* (0, 0, 0, 1) */
		}
		m->raw_known = ~0ull & ~(1ull << MEMO_VIEWPORT) & ~(1ull << MEMO_SCISSOR);
		if (memo_on == 2) {
			m->uval = calloc(MEMO_PROGRAMS, sizeof(*m->uval));
			m->recs = calloc(MEMO_CHAIN, sizeof(*m->recs));
			m->arena = malloc(MEMO_ARENA);
			if (m->uval == NULL || m->recs == NULL || m->arena == NULL) {
				m->disabled = true;
				say("redwood-gl: memo: no memory for the records: nothing skipped@NL@");
			}
		}
		say("redwood-gl: memo: following context %p (%zu bytes)%s@NL@", (void *)e, sizeof(struct memo),
		    memo_on == 2 ? ", the cached prefix of display frames skipped" : "");
	}
	return e->memo;
}

static void
memo_free(struct eagl *e)
{
	struct memo *m = e->memo;

	if (m == NULL) {
		return;
	}
	if (m->uval != NULL) {
		for (unsigned p = 0; p < MEMO_PROGRAMS; p++) {
			for (unsigned l = 0; l < MEMO_LOCATIONS; l++) {
				free(m->uval[p][l]);
			}
		}
		free(m->uval);
	}
	free(m->recs);
	free(m->arena);
	free(m);
	e->memo = NULL;                 /* (the cache texture goes with the context) */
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

/* what a texture holds: its content id, and for a shown surface that is its memory, the surface's seed */
static uint64_t
memo_tex_content(struct memo *m, struct eagl *e, GLuint name, struct memo_tex *t)
{
	uint64_t h = memo_ctid(m, t);

	if (t != NULL && t->shared) {
		struct image *image = image_of(e, name);

		if (image != NULL && image->surface != NULL) {
			/* (the GPU reads its memory, no refill: whoever writes it moves the seed - eagl's target_to_surface() too) */
			h = memo_mix(memo_mix(h, IOSurfaceGetID(image->surface)), IOSurfaceGetSeed(image->surface));
		}
	}
	return h;
}

static uint64_t
memo_tex_sig(struct memo *m, struct eagl *e, GLuint name, bool *unknown)
{
	struct memo_tex *t = memo_tex(m, name);
	uint64_t par[2];

	if (t == NULL) {
		*unknown = true;
		return 0;
	}
	memcpy(par, t->par, sizeof(par));
	return memo_mix(memo_mix(memo_tex_content(m, e, name, t), par[0]), par[1]);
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
		m->overflow_total++;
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
		m->overflow_total++;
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
memo_entry(struct memo *m, uint64_t sig, uint64_t area, bool covers, bool ok)
{
	if (m->entries == 0) {
		m->base_free = covers;
	}
	if (ok && m->ok_run == m->entries) {
		m->ok_run++;
	}
	m->chain = memo_mix(m->chain, sig);
	if (m->entries < MEMO_CHAIN) {
		m->entry[m->cur][m->entries].chain = m->chain;
		m->entry[m->cur][m->entries].area = area;
		m->entry[m->cur][m->entries].ok = ok;
	}
	m->entries++;
	m->area += area;
}

/* ---- (patch_memo.py) glmemo=2: the cached prefix ---------------------------------------------------- */

static void group_read(struct eagl *e, GLuint texture);

/* a canvas draw that can be recorded and drawn again by the library alone (no program of eagl's own in it) */
static bool
memo_replayable(struct memo *m, struct eagl *e, GLenum type, const void *indices)
{
	GLuint p = e->program, b0 = e->bound[0];

	if (m->uval == NULL || p == 0 || p >= MEMO_PROGRAMS || m->ubad[p] || (m->buffers & 3) ||
	    !(m->raw_known >> MEMO_VIEWPORT & 1) || ((m->caps & MEMO_CAP_SCISSOR) && !(m->raw_known >> MEMO_SCISSOR & 1))) {
		return false;
	}
	if (indices != NULL && type != 0x1401 && type != 0x1403 && type != 0x1405) {
		return false;
	}
	/* (a group with a vibrant layer in it, laid over the canvas: group_draw_begin() draws it with programs of its own) */
	if (group_vibrant_on && b0 != 0 && b0 != e->colour && e->groups != NULL && b0 < GROUP_TEXTURES &&
	    e->groups[b0].state == GROUP_VIBRANT) {
		return false;
	}
	for (unsigned a = 0; a < 8; a++) {
		if ((m->attr_on >> a & 1) && e->arrays[a].pointer == NULL) {
			return false;
		}
	}
	return true;
}

/* what the draw path does for a draw with a program besides drawing it (group_draw_begin(), plain_draw_begin()) */
static void
memo_skipped(struct eagl *e)
{
	if (group_vibrant_on && e->colour != 0 && e->framebuffer != 0 && e->groups != NULL) {
		for (unsigned unit = 0; unit < 4; unit++) {
			group_read(e, e->bound[unit]);
		}
	}
	clear_now(e);
}

static void *
memo_alloc(struct memo *m, size_t n, uint32_t *off)
{
	size_t at = (m->arena_used + 7) & ~(size_t)7;

	if (m->arena == NULL || n > MEMO_ARENA || at + n > MEMO_ARENA) {
		return NULL;
	}
	m->arena_used = at + n;
	*off = (uint32_t)at;
	return m->arena + at;
}

/* a canvas entry left out (into 0), or a draw into a texture put off: what it needs to be drawn later. false: no room */
static bool
memo_record(struct eagl *e, struct memo *m, bool clear, GLbitfield mask, GLenum mode, GLsizei count, GLenum type,
    const void *indices, unsigned lo, unsigned hi, GLuint into, bool whole, uint64_t px)
{
	struct memo_rec *r;
	struct memo_tex *it;
	uint8_t *at;

	if (m->recs == NULL || m->nrecs == MEMO_CHAIN) {
		return false;
	}
	r = &m->recs[m->nrecs];
	memset(r, 0, sizeof(*r));
	r->clear = clear;
	r->whole = whole;
	r->into = into;
	r->px = px > 0xffffffffu ? 0xffffffffu : (uint32_t)px;
	r->mask = mask;
	r->caps = m->caps;
	memcpy(r->cap_other, m->cap_other, sizeof(r->cap_other));
	memcpy(r->cap_other_on, m->cap_other_on, sizeof(r->cap_other_on));
	memcpy(r->raw, m->raw, sizeof(r->raw));
	if (!clear) {
		GLuint p = e->program;
		size_t need = 0;

		r->program = p;
		r->pgen = m->pgen[p];
		r->uset = m->uset[p];
		m->ppend[p] = memo_now(m);
		for (unsigned l = 0; l < MEMO_LOCATIONS; l++) {
			if (r->uset >> l & 1) {
				need += sizeof(struct memo_uval) + ((m->uval[p][l]->bytes + 7u) & ~7u);
			}
		}
		if (need != 0) {
			if ((at = memo_alloc(m, need, &r->uni_off)) == NULL) {
				return false;
			}
			r->uni_len = (uint32_t)need;
			for (unsigned l = 0; l < MEMO_LOCATIONS; l++) {
				const struct memo_uval *u = m->uval[p][l];
				struct memo_uval head;

				if (!(r->uset >> l & 1)) {
					continue;
				}
				head.kind = u->kind;
				head.bytes = u->bytes;
				head.cap = 0;
				head.loc = (uint16_t)l;
				memcpy(at, &head, sizeof(head));
				memcpy(at + sizeof(head), u->data, u->bytes);
				at += sizeof(head) + ((u->bytes + 7u) & ~7u);
			}
		}
		for (unsigned u = 0; u < 8; u++) {
			struct memo_tex *t;

			r->bound[u] = e->bound[u];
			if (e->bound[u] != 0 && (t = memo_tex(m, e->bound[u])) != NULL) {
				r->content[u] = memo_ctid(m, t);
				memcpy(r->par[u], t->par, sizeof(r->par[u]));
				t->pend = memo_now(m);          /* (a write into it from here on draws the records first) */
			}
		}
		r->attr_on = m->attr_on;
		for (unsigned a = 0; a < 8; a++) {
			size_t elem, step, n;
			uint32_t off;

			if (!(m->attr_on >> a & 1)) {
				continue;
			}
			elem = memo_attrib_size(e->arrays[a].size, e->arrays[a].type);
			step = e->arrays[a].stride > 0 ? (size_t)e->arrays[a].stride : elem;
			n = (size_t)(hi - lo) * step + elem;
			if ((at = memo_alloc(m, n, &off)) == NULL) {
				return false;
			}
			memcpy(at, (const uint8_t *)e->arrays[a].pointer + (size_t)lo * step, n);
			r->attr[a].size = e->arrays[a].size;
			r->attr[a].type = e->arrays[a].type;
			r->attr[a].norm = m->attr_norm[a];
			r->attr[a].stride = e->arrays[a].stride;
			r->attr[a].off = off;
		}
		r->mode = mode;
		r->count = count;
		r->type = indices != NULL ? type : 0;
		if (indices != NULL) {
			size_t isz = type == 0x1401 ? 1 : type == 0x1403 ? 2 : 4;

			if ((at = memo_alloc(m, (size_t)count * isz, &r->idx_off)) == NULL) {
				return false;
			}
			for (GLsizei i = 0; i < count; i++) {
				uint32_t v = memo_index(indices, type, 0, i) - lo;      /* (the vertices copied from lo on) */
				uint16_t v16 = (uint16_t)v;

				if (isz == 1) {
					at[i] = (uint8_t)v;
				} else if (isz == 2) {
					memcpy(at + 2 * (size_t)i, &v16, 2);
				} else {
					memcpy(at + 4 * (size_t)i, &v, 4);
				}
			}
		}
	}
	if (into != 0) {
		if ((it = memo_tex(m, into)) != NULL) {
			it->lazy = memo_now(m);
			it->lframe = m->frame + 1;
		}
		m->nlazy++;
		m->sk_lazy++;
		m->sk_lazy_px += px;
	}
	m->nrecs++;
	return true;
}

/* a uniform of the program in use, by the kind memo_uniform() was told */
static void
memo_uset(GLint loc, unsigned kind, unsigned bytes, const void *data)
{
	const GLfloat *f = data;
	const GLint *i = data;
	GLboolean t = (kind & 256) != 0;

	switch (kind & 255) {
	case 1: case 9: glUniform1fv(loc, (GLsizei)(bytes / 4), f); break;
	case 2: case 10: glUniform2fv(loc, (GLsizei)(bytes / 8), f); break;
	case 3: case 11: glUniform3fv(loc, (GLsizei)(bytes / 12), f); break;
	case 4: case 12: glUniform4fv(loc, (GLsizei)(bytes / 16), f); break;
	case 5: case 13: glUniform1iv(loc, (GLsizei)(bytes / 4), i); break;
	case 6: case 14: glUniform2iv(loc, (GLsizei)(bytes / 8), i); break;
	case 7: case 15: glUniform3iv(loc, (GLsizei)(bytes / 12), i); break;
	case 8: case 16: glUniform4iv(loc, (GLsizei)(bytes / 16), i); break;
	case 17: glUniformMatrix2fv(loc, (GLsizei)(bytes / 16), t, f); break;
	case 18: glUniformMatrix3fv(loc, (GLsizei)(bytes / 36), t, f); break;
	case 19: glUniformMatrix4fv(loc, (GLsizei)(bytes / 64), t, f); break;
	default: break;
	}
}

/* one piece of the state followed, as the library is to have it */
static void
memo_apply_slot(unsigned s, const uint32_t *v)
{
	GLfloat f[4];
	GLenum face = s == MEMO_STENCILFUNC || s == MEMO_STENCILOP || s == MEMO_STENCILMASK ? 0x404 : 0x405;

	memcpy(f, v, sizeof(f));
	switch (s) {
	case MEMO_BLENDFUNC: glBlendFuncSeparate(v[0], v[1], v[2], v[3]); break;
	case MEMO_BLENDEQ: glBlendEquationSeparate(v[0], v[1]); break;
	case MEMO_BLENDCOLOR: glBlendColor(f[0], f[1], f[2], f[3]); break;
	case MEMO_COLORMASK: glColorMask(v[0] & 1, v[0] >> 1 & 1, v[0] >> 2 & 1, v[0] >> 3 & 1); break;
	case MEMO_VIEWPORT: glViewport((GLint)v[0], (GLint)v[1], (GLsizei)v[2], (GLsizei)v[3]); break;
	case MEMO_SCISSOR: glScissor((GLint)v[0], (GLint)v[1], (GLsizei)v[2], (GLsizei)v[3]); break;
	case MEMO_DEPTHFUNC: glDepthFunc(v[0]); break;
	case MEMO_DEPTHMASK: glDepthMask((GLboolean)v[0]); break;
	case MEMO_DEPTHRANGE: glDepthRangef(f[0], f[1]); break;
	case MEMO_STENCILFUNC: case MEMO_STENCILFUNC_BACK: glStencilFuncSeparate(face, v[0], (GLint)v[1], v[2]); break;
	case MEMO_STENCILOP: case MEMO_STENCILOP_BACK: glStencilOpSeparate(face, v[0], v[1], v[2]); break;
	case MEMO_STENCILMASK: case MEMO_STENCILMASK_BACK: glStencilMaskSeparate(face, v[0]); break;
	case MEMO_CULLFACE: glCullFace(v[0]); break;
	case MEMO_FRONTFACE: glFrontFace(v[0]); break;
	case MEMO_LINEWIDTH: glLineWidth(f[0]); break;
	case MEMO_POLYOFFSET: glPolygonOffset(f[0], f[1]); break;
	case MEMO_SAMPLECOVERAGE: glSampleCoverage(f[0], (GLboolean)v[1]); break;
	case MEMO_CLEARCOLOR: glClearColor(f[0], f[1], f[2], f[3]); break;
	case MEMO_CLEARSTENCIL: glClearStencil((GLint)v[0]); break;
	case MEMO_CLEARDEPTH: glClearDepthf(f[0]); break;
	case MEMO_ALPHAFUNC: break;     /* (not OpenGL ES 3's) */
	default:
		if (s >= MEMO_VATTR && s < MEMO_VATTR + 8) {
			glVertexAttrib4fv(s - MEMO_VATTR, f);
		}
		break;
	}
}

static const GLenum memo_cap_enum[MEMO_CAPS] = {
	0x0be2, 0x0c11, 0x0b90, 0x0b71, 0x0b44, 0x0bd0, 0x0bc0, 0x8037, 0x809e, 0x80a0, 0x0bf2, 0x8c89, 0x8d69
};

/* a texture parameter as it is set: 0 is GL's default (mag, min, wrap s, wrap t) */
static GLint
memo_par_value(unsigned i, uint16_t v)
{
	static const GLint defaults[4] = { 0x2601, 0x2702, 0x2901, 0x2901 };

	return v != 0 ? (GLint)v : defaults[i];
}

/* (copy-on-write) the side texture that holds what 
ame held when it was ctid, or 0 */
static GLuint
memo_cow_find(struct memo *m, GLuint name, uint64_t ctid)
{
	for (unsigned i = 0; i < m->ncow; i++) {
		if (m->cow[i].name == name && m->cow[i].ctid == ctid) {
			return m->cow[i].side;
		}
	}
	return 0;
}

/* the records are gone (drawn, or the cache drawn instead): their side textures back to the pool */
static void
memo_release_sides(struct memo *m)
{
	for (unsigned i = 0; i < MEMO_SIDES; i++) {
		m->side[i].busy = false;
	}
	m->ncow = 0;
}

/* draw one record into the framebuffer bound, then put back all it touched; false: it is not what it was */
static bool
memo_replay_one(struct eagl *e, struct memo *m, const struct memo_rec *r)
{
	uint64_t slots = 0;
	uint32_t caps = (r->caps ^ m->caps) & ((1u << MEMO_CAPS) - 1), units = 0, locs = 0, sides = 0;
	unsigned others = 0;
	bool good = true;
	GLuint p = r->program;

	for (unsigned s = 0; s < MEMO_SLOTS; s++) {
		if (memcmp(r->raw[s], m->raw[s], sizeof(r->raw[s])) != 0) {
			memo_apply_slot(s, r->raw[s]);
			slots |= 1ull << s;
		}
	}
	for (unsigned b = 0; b < MEMO_CAPS; b++) {
		if (caps >> b & 1) {
			(r->caps >> b & 1 ? glEnable : glDisable)(memo_cap_enum[b]);
		}
	}
	for (unsigned i = 0; i < 8 && m->cap_other[i] != 0; i++) {
		uint8_t was = r->cap_other[i] == m->cap_other[i] ? r->cap_other_on[i] : 0;   /* (added since: was off) */

		if (was != m->cap_other_on[i]) {
			(was ? glEnable : glDisable)(m->cap_other[i]);
			others |= 1u << i;
		}
	}
	if (r->clear) {
		glClear(r->mask);
	} else {
		if (r->pgen != m->pgen[p] || (m->uset[p] & ~r->uset) != 0) {
			good = false;           /* (linked again, or a uniform set since that it did not have) */
		}
		if (p != e->program) {
			glUseProgram(p);
		}
		for (const uint8_t *at = m->arena + r->uni_off, *end = at + r->uni_len; at < end;) {
			const struct memo_uval *cur;
			struct memo_uval head;

			memcpy(&head, at, sizeof(head));
			cur = head.loc < MEMO_LOCATIONS ? m->uval[p][head.loc] : NULL;
			if (head.loc < MEMO_LOCATIONS && (cur == NULL || !(m->uset[p] >> head.loc & 1) || cur->kind != head.kind ||
			    cur->bytes != head.bytes || memcmp(cur->data, at + sizeof(head), head.bytes) != 0)) {
				memo_uset((GLint)head.loc, head.kind, head.bytes, at + sizeof(head));
				locs |= 1u << head.loc;
			}
			at += sizeof(head) + ((head.bytes + 7u) & ~7u);
		}
		for (unsigned u = 0; u < 8; u++) {
			struct memo_tex *t = r->bound[u] != 0 ? memo_tex(m, r->bound[u]) : NULL;
			bool rebind = r->bound[u] != e->bound[u], repar = false;
			GLuint side = t != NULL && m->ncow != 0 ? memo_cow_find(m, t->name, r->content[u]) : 0;

			if (side != 0) {
				/* (written since: what it held then is in a side texture) */
				glActiveTexture(GL_TEXTURE0 + u);
				(glBindTexture)(GL_TEXTURE_2D, side);
				for (unsigned i = 0; i < 4; i++) {
					glTexParameteri(GL_TEXTURE_2D, 0x2800 + i, memo_par_value(i, r->par[u][i]));
				}
				units |= 1u << u;
				sides |= 1u << u;
				continue;
			}
			if (r->bound[u] != 0 && t == NULL) {
				good = false;
			} else if (t != NULL) {
				if ((t->lframe != m->frame + 1 && memo_ctid(m, t) != r->content[u]) ||
				    memcmp(t->par + 4, r->par[u] + 4, 4 * sizeof(uint16_t)) != 0) {
					good = false;   /* (an assertion: memo_writing() draws the records before any of that;
							 * a texture with draws put off holds what the records before this one made) */
				}
				repar = memcmp(t->par, r->par[u], 4 * sizeof(uint16_t)) != 0;
			}
			if (!rebind && !repar) {
				continue;
			}
			glActiveTexture(GL_TEXTURE0 + u);
			if (rebind) {
				glBindTexture(GL_TEXTURE_2D, r->bound[u]);
			}
			for (unsigned i = 0; i < 4 && repar; i++) {
				if (t->par[i] != r->par[u][i]) {
					glTexParameteri(GL_TEXTURE_2D, 0x2800 + i, memo_par_value(i, r->par[u][i]));
				}
			}
			units |= 1u << u;
		}
		for (unsigned a = 0; a < 8; a++) {
			bool on = r->attr_on >> a & 1, now = m->attr_on >> a & 1;

			if (on) {
				glVertexAttribPointer(a, r->attr[a].size, r->attr[a].type, r->attr[a].norm, r->attr[a].stride,
				    m->arena + r->attr[a].off);
				if (!now) {
					glEnableVertexAttribArray(a);
				}
			} else if (now) {
				glDisableVertexAttribArray(a);
			}
		}
		if (r->type == 0) {
			glDrawArrays(r->mode, 0, r->count);
		} else {
			glDrawElements(r->mode, r->count, r->type, m->arena + r->idx_off);
		}
		for (unsigned a = 0; a < 8; a++) {
			bool on = r->attr_on >> a & 1, now = m->attr_on >> a & 1;

			if (on && e->arrays[a].size > 0) {
				glVertexAttribPointer(a, e->arrays[a].size, e->arrays[a].type, m->attr_norm[a], e->arrays[a].stride,
				    e->arrays[a].pointer);
			}
			if (on && !now) {
				glDisableVertexAttribArray(a);
			} else if (!on && now) {
				glEnableVertexAttribArray(a);
			}
		}
		for (unsigned u = 0; u < 8; u++) {
			struct memo_tex *t;

			if (!(units >> u & 1)) {
				continue;
			}
			glActiveTexture(GL_TEXTURE0 + u);
			if (sides >> u & 1) {
				glBindTexture(GL_TEXTURE_2D, e->bound[u]);
				continue;
			}
			if (r->bound[u] != 0 && (t = memo_tex(m, r->bound[u])) != NULL) {
				for (unsigned i = 0; i < 4; i++) {
					if (t->par[i] != r->par[u][i]) {
						glTexParameteri(GL_TEXTURE_2D, 0x2800 + i, memo_par_value(i, t->par[i]));
					}
				}
			}
			if (r->bound[u] != e->bound[u]) {
				glBindTexture(GL_TEXTURE_2D, e->bound[u]);
			}
		}
		if (units != 0) {
			glActiveTexture(GL_TEXTURE0 + e->unit);
		}
		for (unsigned l = 0; l < MEMO_LOCATIONS; l++) {
			const struct memo_uval *cur = m->uval[p][l];

			if ((locs >> l & 1) && cur != NULL && (m->uset[p] >> l & 1)) {
				memo_uset((GLint)l, cur->kind, cur->bytes, cur->data);
			}
		}
		if (p != e->program) {
			glUseProgram(e->program);
		}
	}
	for (unsigned i = 0; i < 8; i++) {
		if (others >> i & 1) {
			(m->cap_other_on[i] ? glEnable : glDisable)(m->cap_other[i]);
		}
	}
	for (unsigned b = 0; b < MEMO_CAPS; b++) {
		if (caps >> b & 1) {
			(m->caps >> b & 1 ? glEnable : glDisable)(memo_cap_enum[b]);
		}
	}
	for (unsigned s = 0; s < MEMO_SLOTS; s++) {
		if (slots >> s & 1) {
			memo_apply_slot(s, m->raw[s]);
		}
	}
	return good;
}

/* the records waiting, in the order they came, each into what it was for: the display's texture (skip_dst) or its own */
static void
memo_replay(struct eagl *e, struct memo *m)
{
	GLint read = 0, draw = 0;
	GLsizei tw, th;
	bool display, rebind, saved = false;
	unsigned bad = 0;
	GLuint held = 0;                /* what our framebuffer is bound with (0: CoreAnimation's own is bound) */

	if (m->nrecs == 0) {
		m->arena_used = 0;
		return;
	}
	clear_now(e);
	memo_target(m, e, &display, &tw, &th);
	rebind = !display || canvas_map(e->colour) != m->skip_dst;      /* (the frame went on elsewhere) */
	for (unsigned i = 0; i < m->nrecs; i++) {
		const struct memo_rec *r = &m->recs[i];
		GLuint want = r->into != 0 ? r->into : rebind ? m->skip_dst : 0;

		if (want != held) {
			if (!saved) {
				glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &read);
				glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
				saved = true;
			}
			if (want == 0) {
				glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
			} else {
				/* (a texture through a framebuffer of ours) */
				if (e->writer == 0) {
					glGenFramebuffers(1, &e->writer);
				}
				glBindFramebuffer(GL_DRAW_FRAMEBUFFER, e->writer);
				(glFramebufferTexture2D)(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, want, 0);
			}
			held = want;
		}
		bad += !memo_replay_one(e, m, r);
	}
	if (saved) {
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
	}
	m->sk_replayed += m->nrecs;
	if (bad != 0) {
		m->sk_unreplayable += bad;
		m->pause = MEMO_PAUSE;
	}
	m->nrecs = m->nlazy = 0;
	m->arena_used = 0;
	memo_release_sides(m);
	m->stamp++;                     /* (nothing waits: no texture or program is marked) */
}

/*
 * (glmemo=2) something is about to change what a record left out reads and cannot be copied first (a
 * texture's levels or IOSurface, its program linked again, a uniform location it did not have, no room
 * for a copy): the records are drawn first, as on a mismatch, and the rest of this frame's prefix is
 * drawn as usual ("early replays", by cause).
 */
static void
memo_early(struct eagl *e, struct memo *m, int cause)
{
	GLint bound = 0, unit = 0;

	glGetIntegerv(0x84e0, &unit);                   /* GL_ACTIVE_TEXTURE: (eagl may be between binds of its own) */
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
	m->sk_early++;
	m->sk_cause[cause]++;
	memo_replay(e, m);
	m->skipping = false;
	glActiveTexture((GLenum)unit);
	(glBindTexture)(GL_TEXTURE_2D, (GLuint)bound);  /* (the library's name: no canvas_map) */
}

/*
 * (glmemolazy) what was put off is looked at after all, or written over: all records are drawn now. Inside
 * the cached start that is an early replay; after it only the put-off ones wait ("drawn late").
 */
static void
memo_needed(struct eagl *e, struct memo *m, int cause)
{
	GLint bound = 0, unit = 0;

	if (m->nrecs == 0) {
		return;
	}
	m->sk_lazy_late += m->nlazy;
	if (m->skipping) {
		memo_early(e, m, cause);
		return;
	}
	glGetIntegerv(0x84e0, &unit);
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
	memo_replay(e, m);
	glActiveTexture((GLenum)unit);
	(glBindTexture)(GL_TEXTURE_2D, (GLuint)bound);
}

/* a side texture of this size and kind, free; 0: none, and no room for one */
static GLuint
memo_side(struct eagl *e, struct memo *m, GLsizei w, GLsizei h, GLenum ifmt, GLenum fmt, GLenum type)
{
	size_t bytes = (size_t)w * (size_t)h * bytes_a_pixel(fmt, type), used = 0;
	int pick = -1;

	(void)e;
	for (int i = 0; i < MEMO_SIDES; i++) {
		if (m->side[i].tex != 0 && !m->side[i].busy && m->side[i].w == w && m->side[i].h == h &&
		    m->side[i].ifmt == ifmt && m->side[i].fmt == fmt && m->side[i].type == type) {
			m->side[i].busy = true;
			return m->side[i].tex;
		}
	}
	for (int i = 0; i < MEMO_SIDES; i++) {
		if (m->side[i].tex != 0) {
			used += (size_t)m->side[i].w * (size_t)m->side[i].h * bytes_a_pixel(m->side[i].fmt, m->side[i].type);
		}
	}
	/* a free slot, else a free side texture of another size given up */
	for (int i = 0; i < MEMO_SIDES && pick < 0; i++) {
		if (m->side[i].tex == 0) {
			pick = i;
		}
	}
	for (int i = 0; i < MEMO_SIDES && pick < 0; i++) {
		if (!m->side[i].busy) {
			pick = i;
		}
	}
	if (pick >= 0 && m->side[pick].tex != 0) {
		used -= (size_t)m->side[pick].w * (size_t)m->side[pick].h * bytes_a_pixel(m->side[pick].fmt, m->side[pick].type);
	}
	if (pick < 0 || used + bytes > MEMO_SIDE_BYTES) {
		return 0;
	}
	{
		GLint bound = 0;

		if (m->side[pick].tex != 0) {
			glDeleteTextures(1, &m->side[pick].tex);
		}
		glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
		glGenTextures(1, &m->side[pick].tex);
		(glBindTexture)(GL_TEXTURE_2D, m->side[pick].tex);
		glTexImage2D(GL_TEXTURE_2D, 0, (GLint)ifmt, w, h, 0, fmt, type, NULL);
		(glBindTexture)(GL_TEXTURE_2D, (GLuint)bound);
	}
	m->side[pick].w = w;
	m->side[pick].h = h;
	m->side[pick].ifmt = ifmt;
	m->side[pick].fmt = fmt;
	m->side[pick].type = type;
	m->side[pick].busy = true;
	return m->side[pick].tex;
}

/*
 * (copy-on-write) `t`, which records left out sample, is about to be written: what it holds now into a
 * side texture, which they sample when drawn. 0: done; else the cause of an early replay instead.
 */
static int
memo_cow(struct eagl *e, struct memo *m, struct memo_tex *t, int cause)
{
	GLuint side;

	if (t->name == m->skip_dst || (canvas_tex != 0 && t->name == canvas_tex) || t->ifmt == 0 || t->w == 0 || t->h == 0 ||
	    (t->par[1] != 0x2600 && t->par[1] != 0x2601) || t->par[4] != 0 || t->par[5] != 0) {
		return cause;           /* (the canvas; or not one made here with glTexImage2D; or mipmapped) */
	}
	if (m->ncow == MEMO_SIDES || (side = memo_side(e, m, t->w, t->h, t->ifmt, t->fmt, t->type)) == 0) {
		return MEMO_W_POOL;
	}
	clear_now(e);                   /* (a clear put off is part of what it holds) */
	if (m->cmask != 15) {
		glColorMask(1, 1, 1, 1);
	}
	canvas_blit(e, t->name, side, t->w, t->h);
	if (m->cmask != 15) {
		glColorMask(m->cmask & 1, m->cmask >> 1 & 1, m->cmask >> 2 & 1, m->cmask >> 3 & 1);
	}
	m->cow[m->ncow].name = t->name;
	m->cow[m->ncow].ctid = memo_ctid(m, t);
	m->cow[m->ncow].side = side;
	m->ncow++;
	m->sk_cow++;
	m->sk_cow_px += (uint64_t)t->w * t->h;
	t->pend = 0;                    /* (records from here on sample what it holds next) */
	return 0;
}

static void
memo_writing(struct eagl *e, struct memo *m, struct memo_tex *t, int cause)
{
	if (t == NULL || m->nrecs == 0) {
		return;
	}
	if (t->lazy == memo_now(m)) {
		memo_needed(e, m, cause);       /* (glmemolazy: draws into it wait - they come first; no copy of it can be made) */
	} else if (t->pend == memo_now(m)) {
		if (cause == MEMO_W_DRAW || cause == MEMO_W_UPLOAD || cause == MEMO_W_DELETE) {
			cause = memo_cow(e, m, t, cause);
		}
		if (cause != 0 || t->pend == memo_now(m)) {
			memo_needed(e, m, cause);
		}
	}
}

/* eagl's own writes into a texture (an IOSurface refill or attach, a group made flat): by its library name */
static void
memo_tex_writing(struct eagl *e, GLuint texture, int cause)
{
	struct memo *m = e != NULL ? e->memo : NULL;

	if (m != NULL && m->nrecs != 0) {
		memo_writing(e, m, memo_tex(m, texture), cause);
	}
}

static void
memo_program_writing(struct eagl *e, struct memo *m, GLuint program)
{
	if (program < MEMO_PROGRAMS && m->nrecs != 0 && m->ppend[program] == memo_now(m)) {
		memo_needed(e, m, MEMO_W_PROGRAM);
	}
}

/*
 * (glmemolazy) records put off that nobody can see any more are dropped: those into a texture ahead of a clear
 * of all of it - a record's, or one made now, after all the records (`gone`) - unless a record that stays
 * samples the texture in between. Those left are stamped anew.
 */
static void
memo_prune(struct memo *m, GLuint gone)
{
	struct {
		GLuint name;
		bool dead;
	} st[32];
	unsigned ns = 0, kept = 0;
	uint8_t drop[MEMO_CHAIN];
	bool full = false;

	if (gone != 0) {
		st[0].name = gone;
		st[0].dead = true;
		ns = 1;
	}
	for (unsigned i = m->nrecs; i-- > 0;) {
		const struct memo_rec *r = &m->recs[i];
		unsigned k;

		drop[i] = 0;
		if (r->into != 0 && !full) {
			for (k = 0; k < ns && st[k].name != r->into; k++) {
			}
			if (k < ns && st[k].dead) {
				drop[i] = 1;            /* (cleared before anyone looked) */
				continue;
			}
			if (r->clear && r->whole) {
				if (k == ns && ns == 32) {
					full = true;    /* (too many textures: the rest stay) */
				} else {
					if (k == ns) {
						st[ns++].name = r->into;
					}
					st[k].dead = true;
				}
			}
		}
		for (unsigned u = 0; u < 8 && !r->clear; u++) {
			for (k = 0; k < ns; k++) {
				if (st[k].name == r->bound[u]) {
					st[k].dead = false;     /* (a record that stays reads it here) */
				}
			}
		}
	}
	m->stamp++;
	m->nlazy = 0;
	for (unsigned i = 0; i < m->nrecs; i++) {
		struct memo_rec *r = &m->recs[i];
		struct memo_tex *t;

		if (drop[i]) {
			m->sk_lazy_never++;
			m->sk_lazy_never_px += r->px;
			continue;
		}
		if (r->into != 0) {
			if ((t = memo_tex(m, r->into)) != NULL) {
				t->lazy = memo_now(m);
			}
			m->nlazy++;
		}
		if (!r->clear) {
			if (r->program < MEMO_PROGRAMS) {
				m->ppend[r->program] = memo_now(m);
			}
			for (unsigned u = 0; u < 8; u++) {
				/* (one copied aside for it already needs no more watching) */
				if (r->bound[u] != 0 && (t = memo_tex(m, r->bound[u])) != NULL &&
				    memo_cow_find(m, t->name, r->content[u]) == 0) {
					t->pend = memo_now(m);
				}
			}
		}
		if (kept != i) {
			m->recs[kept] = *r;
		}
		kept++;
	}
	m->nrecs = kept;
	if (kept == 0) {
		m->arena_used = 0;
		memo_release_sides(m);
	}
}

/*
 * (glmemolazy) clear_now(): the clear put off, of all of `texture`, is about to be made. Every record came
 * before it: memo_draw() and memo_clear() have a clear that waits made before they put anything off.
 */
static void
memo_cleared(struct eagl *e, GLuint texture)
{
	struct memo *m = e != NULL ? e->memo : NULL;
	struct memo_tex *t;

	if (m == NULL || m->nlazy == 0 || (t = memo_tex(m, texture)) == NULL || t->lazy != memo_now(m)) {
		return;
	}
	memo_prune(m, texture);
	if (m->nrecs != 0 && (t->lazy == memo_now(m) || t->pend == memo_now(m))) {
		/* (a record that stays reads it: all that waits is drawn first, then the clear is made) */
		GLbitfield unclear = e->unclear;

		e->unclear = 0;
		memo_needed(e, m, MEMO_W_DRAW);
		e->unclear = unclear;
	}
}

/* (glmemolazy) my_glClear(): is the clear memo_clear() was just told of one of a whole texture, to be made? */
static GLuint
memo_clear_whole(struct eagl *e)
{
	struct memo *m = e != NULL ? e->memo : NULL;

	return m != NULL ? m->clear_whole : 0;
}

/* (glmemolazy) something reads pixels, or a call this does not follow is made: nothing may wait */
static void
memo_reads(struct eagl *e)
{
	struct memo *m = e != NULL ? e->memo : NULL;

	if (m != NULL && m->nlazy != 0) {
		memo_needed(e, m, MEMO_W_DRAW);
	}
}
static void
memo_invalidate(struct memo *m)
{
	if (m->cache_valid) {
		m->sk_invalid++;
	}
	m->cache_valid = false;
	m->short_run = 0;
}

/* the canvas as entry P left it, into the cache (after that entry was drawn) */
static void
memo_capture_flush(struct eagl *e, struct memo *m)
{
	m->cap_pending = false;
	clear_now(e);                   /* (entry P may be a clear, put off) */
	if (m->cache_tex != 0 && (m->cache_w != m->cache_tex_w || m->cache_h != m->cache_tex_h)) {
		glDeleteTextures(1, &m->cache_tex);
		m->cache_tex = 0;
	}
	if (m->cache_tex == 0) {
		GLint bound = 0;

		glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
		glGenTextures(1, &m->cache_tex);
		(glBindTexture)(GL_TEXTURE_2D, m->cache_tex);
		glTexImage2D(GL_TEXTURE_2D, 0, GL_BGRA, m->cache_w, m->cache_h, 0, GL_BGRA, GL_UNSIGNED_BYTE, NULL);
		(glBindTexture)(GL_TEXTURE_2D, (GLuint)bound);
		m->cache_tex_w = m->cache_w;
		m->cache_tex_h = m->cache_h;
	}
	while (glGetError() != 0) {
	}
	canvas_blit(e, m->cap_src, m->cache_tex, m->cache_w, m->cache_h);
	if (glGetError() != 0) {
		m->disabled = true;
		m->cache_valid = false;
		say("redwood-gl: memo: the canvas cannot be copied into a texture of its size: nothing skipped from now on@NL@");
		return;
	}
	m->cache_valid = true;
	m->short_run = 0;
	m->sk_captures++;
}

/* (glmemo=2) the canvas entry just counted (memo_entry()): left out (true), or drawn as usual */
static bool
memo_decide(struct eagl *e, struct memo *m, bool clear, GLbitfield mask, GLenum mode, GLsizei count, GLenum type,
    const void *indices, unsigned lo, unsigned hi, GLsizei tw, GLsizei th, bool ok)
{
	unsigned j = m->entries - 1;

	if (m->disabled) {
		return false;
	}
	if (m->cap_p != 0 && j == m->cap_p - 1) {
		/* the frame to capture: entries 1..P as in the last frame (and so as the frame before it) */
		if (j < MEMO_CHAIN && j < m->recorded[m->cur ^ 1] && m->ok_run == m->entries && m->base_free &&
		    m->entry[m->cur ^ 1][j].chain == m->chain) {
			for (unsigned i = 0; i <= j; i++) {
				m->cache_chain[i] = m->entry[m->cur][i].chain;
			}
			m->cache_p = j + 1;
			m->cache_w = tw;
			m->cache_h = th;
			m->cap_src = canvas_map(e->colour);
			m->cap_pending = true;
		}
		m->cap_p = 0;
	}
	if (!m->skipping) {
		return false;
	}
	if (j == 0) {
		m->skip_dst = canvas_map(e->colour);
	}
	if (m->cache_valid && j < m->cache_p && m->chain == m->cache_chain[j] && ok && tw == m->cache_w && th == m->cache_h &&
	    canvas_map(e->colour) == m->skip_dst) {
		if (j == m->cache_p - 1) {
			/* the whole prefix: the cache over the canvas */
			clear_now(e);
			if (m->cmask != 15) {
				glColorMask(1, 1, 1, 1);
			}
			canvas_blit(e, m->cache_tex, m->skip_dst, m->cache_w, m->cache_h);
			if (m->cmask != 15) {
				glColorMask(m->cmask & 1, m->cmask >> 1 & 1, m->cmask >> 2 & 1, m->cmask >> 3 & 1);
			}
			{
				unsigned kept = 0;      /* (the canvas records go; glmemolazy: those put off wait) */

				for (unsigned i = 0; i < m->nrecs; i++) {
					if (m->recs[i].into != 0) {
						if (kept != i) {
							m->recs[kept] = m->recs[i];
						}
						kept++;
					}
				}
				m->nrecs = kept;
			}
			memo_prune(m, 0);               /* (stamps anew; with none left: the arena and the side textures free) */
			m->skipping = false;
			m->sk_frames++;
			m->sk_entries += m->cache_p;
			for (unsigned i = 0; i < m->cache_p; i++) {
				m->sk_area += m->entry[m->cur][i].area;
			}
			return true;
		}
		if (memo_record(e, m, clear, mask, mode, count, type, indices, lo, hi, 0, false, 0)) {
			return true;
		}
		m->sk_fallback++;               /* (no room: what is recorded is drawn, and this one) */
	} else {
		m->sk_mismatch++;
		if (tw != m->cache_w || th != m->cache_h) {
			memo_invalidate(m);
		}
	}
	memo_replay(e, m);
	m->skipping = false;
	return false;
}

/* (glmemo=2, at a display frame's end) what the next frame does: capture, skip, or neither */
static void
memo_next(struct memo *m, unsigned l)
{
	const struct memo_entry *done = m->entry[m->cur ^ 1];      /* (the frame just ended; memo_present() swapped) */
	unsigned n = m->recorded[m->cur ^ 1], p;

	m->nrecs = m->nlazy = 0;
	m->arena_used = 0;
	memo_release_sides(m);
	m->stamp++;
	m->cap_p = 0;
	m->skipping = false;
	if (m->disabled) {
		return;
	}
	if (m->overflow_total != m->overflow_seen) {
		m->overflow_seen = m->overflow_total;
		memo_invalidate(m);
	}
	if (m->cache_valid) {
		/* (the frame against the cache, not against the frame before: one odd frame is not two) */
		for (p = 0; p < m->cache_p && p < n && done[p].chain == m->cache_chain[p]; p++) {
		}
		if (p < m->cache_p) {
			if (++m->short_run >= 2) {
				memo_invalidate(m);
			}
		} else {
			m->short_run = 0;
		}
	}
	if (m->pause != 0) {
		m->pause--;
	}
	if (!m->cache_valid && m->pause == 0 && l >= 4 && m->base_free) {
		for (p = 0; p < l && p < n && done[p].ok; p++) {
		}
		if (p >= 4) {
			m->cap_p = p;
		}
	}
	m->skipping = m->cache_valid && m->pause == 0;
}

/* a draw (true: glmemo=2 leaves it out) */
static bool
memo_draw(struct eagl *e, GLenum mode, GLint first, GLsizei count, GLenum type, const void *indices)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;
	struct group_texture *g = NULL;
	bool unknown = false, display, lazy;
	GLsizei tw, th;
	GLuint target;
	unsigned lo = 0, hi = 0;
	uint64_t h, area;

	if (m == NULL || count <= 0) {
		return false;
	}
	if (m->cap_pending) {
		memo_capture_flush(e, m);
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
	/* (glmemolazy) inside the cached start, into a texture of CoreAnimation's own: put off, if it can be drawn later */
	lazy = memo_lazy && memo_on == 2 && m->skipping && !m->disabled && !display && t != NULL && t->ifmt != 0 && !unknown &&
	    !eagl_tracing && !(m->caps & (3u << 2)) && image_of(e, target) == NULL && memo_replayable(m, e, type, indices);
	for (unsigned u = 0; u < 8 && lazy; u++) {
		lazy = e->bound[u] != target;   /* (one that reads what it draws into is made at once) */
	}
	if (lazy && (g = group_of(e, target)) != NULL && g->state == GROUP_VIBRANT) {
		lazy = false;
	}
	if (lazy && e->unclear != 0) {
		/* (a clear that waits comes before this draw: made now, as the draw path would; it may draw all that waits) */
		clear_now(e);
		lazy = m->skipping;
	}
	if (!lazy) {
		memo_writing(e, m, t, MEMO_W_DRAW);
	}
	if (t != NULL) {
		t->ctid = memo_mix(memo_ctid(m, t), h);
	}
	if (display) {
		bool ok = memo_on == 2 && !unknown && memo_replayable(m, e, type, indices);

		area = memo_area(m, e, mode, first, count, type, indices, tw, th);
		memo_entry(m, h, area, !(m->caps & MEMO_CAP_BLEND) && m->cmask == 15 && area >= (uint64_t)tw * (uint64_t)th, ok);
		if (memo_on == 2 && memo_decide(e, m, false, 0, mode, count, type, indices, lo, hi, tw, th, ok)) {
			return true;
		}
	} else if (target != 0) {
		memo_wrote(m, t);
		if (lazy) {
			area = memo_area(m, e, mode, first, count, type, indices, tw, th);
			if (memo_record(e, m, false, 0, mode, count, type, indices, lo, hi, target, false, area)) {
				if (g != NULL) {
					g->state = GROUP_NONE;  /* (as group_draw_begin() leaves what a plain draw goes into) */
				}
				return true;
			}
			m->sk_fallback++;               /* (no room: what waits is drawn, and this one) */
			memo_needed(e, m, MEMO_W_POOL);
		}
	}
	for (unsigned u = 0; u < 8 && m->nlazy != 0; u++) {
		struct memo_tex *from = e->bound[u] != 0 ? memo_tex(m, e->bound[u]) : NULL;

		if (from != NULL && from->lazy == memo_now(m)) {
			memo_needed(e, m, MEMO_W_DRAW);         /* (made now, and it may sample what was put off) */
		}
	}
	return false;
}

/* a clear (true: glmemo=2 leaves it out) */
static bool
memo_clear(struct eagl *e, GLbitfield mask)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;
	bool unknown = false, display, whole, lazy;
	GLsizei tw, th;
	GLuint target;
	uint64_t h, area;
	int x0 = 0, y0 = 0, x1, y1;

	if (m == NULL) {
		return false;
	}
	m->clear_whole = 0;
	if (m->cap_pending) {
		memo_capture_flush(e, m);
	}
	if ((target = memo_target(m, e, &display, &tw, &th)) == 0) {
		return false;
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
	/* (glmemolazy) as for a draw; one made now of all of a texture with draws put off drops them when it is made */
	lazy = memo_lazy && memo_on == 2 && m->skipping && !m->disabled && !display && t != NULL && t->ifmt != 0 && !unknown &&
	    !eagl_tracing && mask == GL_COLOR_BUFFER_BIT && image_of(e, target) == NULL && m->recs != NULL &&
	    (!(m->caps & MEMO_CAP_SCISSOR) || (m->raw_known >> MEMO_SCISSOR & 1));
	if (lazy && e->unclear != 0) {
		clear_now(e);                   /* (the clear before this one: my_glClear() would make it next) */
		lazy = m->skipping;
	}
	if (!lazy) {
		if (whole && !display && t != NULL && m->nlazy != 0 && t->lazy == memo_now(m) && t->pend != memo_now(m)) {
			m->clear_whole = target;        /* (my_glClear() keeps it with the clear put off: memo_cleared()) */
		} else {
			memo_writing(e, m, t, MEMO_W_DRAW);
		}
	}
	if (t != NULL) {
		t->ctid = whole ? memo_mix(0xc1ea4edu, h) : memo_mix(memo_ctid(m, t), h);
	}
	if (display) {
		bool ok = memo_on == 2 && (!(m->caps & MEMO_CAP_SCISSOR) || (m->raw_known >> MEMO_SCISSOR & 1));

		memo_entry(m, h, area, whole, ok);
		if (memo_on == 2) {
			return memo_decide(e, m, true, mask, 0, 0, 0, NULL, 0, 0, tw, th, ok);
		}
	} else {
		memo_wrote(m, t);
		if (lazy) {
			if (memo_record(e, m, true, mask, 0, 0, 0, NULL, 0, 0, target, whole, area)) {
				return true;
			}
			m->sk_fallback++;
			memo_needed(e, m, MEMO_W_POOL);
		}
	}
	return false;
}

/* frame_end(): a display frame goes out (not put off) - compared with the one before; what follows is the next */
static void
memo_present(struct eagl *e)
{
	struct memo *m = e->memo;
	bool shown = false;
	unsigned l = 0;                 /* this frame's entries in common with the last */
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
	if (m->cap_pending) {
		memo_capture_flush(e, m);
	}
	if (m->skipping) {
		/* (glmemo=2) the frame ended inside the cached prefix: what was left out is drawn now */
		m->sk_mismatch++;
		memo_replay(e, m);
		m->skipping = false;
	} else if (m->nrecs != 0) {
		/* (glmemolazy) what was put off and not cleared since: the next frame may look at it */
		m->sk_lazy_late += m->nlazy;
		memo_replay(e, m);
	}
	{
		unsigned n = m->entries < MEMO_CHAIN ? m->entries : MEMO_CHAIN, before = m->recorded[m->cur ^ 1], stale = 0;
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
	if (memo_on == 2) {
		memo_next(m, l);
	}
	m->entries = m->nwrites = m->nsamples = m->ok_run = 0;
	m->chain = m->area = 0;
	m->base_free = false;
	m->frame++;
	now = now_us();
	if (now - m->said >= 1000000) {
		if (m->said != 0 && m->frames != 0) {
			double f = (double)m->frames;
			char skip[640] = "";

			if (memo_on == 2) {
				snprintf(skip, sizeof(skip), "; skip %u frames, %u entries (%.2f Mpx), captures %u, cow %u (%.2f Mpx), mismatches %u, "
				    "early replays %u (draw %u upload %u iosurface %u param %u program %u delete %u pool-full %u), %u records replayed, "
				    "unreplayable %u, fallbacks %u, invalidations %u%s; put off %u (%.2f Mpx), never drawn %u (%.2f Mpx), drawn late %u",
				    m->sk_frames, m->sk_entries, (double)m->sk_area / 1e6,
				    m->sk_captures, m->sk_cow, (double)m->sk_cow_px / 1e6, m->sk_mismatch, m->sk_early, m->sk_cause[MEMO_W_DRAW],
				    m->sk_cause[MEMO_W_UPLOAD], m->sk_cause[MEMO_W_IOSURFACE], m->sk_cause[MEMO_W_PARAM], m->sk_cause[MEMO_W_PROGRAM],
				    m->sk_cause[MEMO_W_DELETE], m->sk_cause[MEMO_W_POOL], m->sk_replayed, m->sk_unreplayable, m->sk_fallback, m->sk_invalid,
				    m->disabled ? " (off)" : m->pause != 0 ? " (paused)" : "", m->sk_lazy, (double)m->sk_lazy_px / 1e6,
				    m->sk_lazy_never, (double)m->sk_lazy_never_px / 1e6, m->sk_lazy_late);
			}
			say("redwood-gl: memo: %u display frames, canvas %.1f entries/frame (%.2f Mpx), common prefix %.1f entries "
			    "(%.2f Mpx), L>=8 in %u, L min %u max %u, base-free %u; stale-ref %u draws in %u frames; unknown %u draws, "
			    "untracked %u calls (last %s), overflow %u%s@NL@", m->frames, (double)m->entries_sum / f,
			    (double)m->area_sum / f / 1e6, (double)m->prefix_sum / f, (double)m->prefix_area_sum / f / 1e6,
			    m->long_prefix, m->lmin, m->lmax, m->base_free_n, m->stale, m->stale_frames, m->unknown, m->untracked,
			    m->untracked != 0 ? eagl_slot_name(m->last_other) : "-", m->overflow, skip);
		}
		m->said = now;
		m->frames = m->entries_sum = m->prefix_sum = m->long_prefix = m->lmax = m->base_free_n = 0;
		m->stale = m->stale_frames = m->unknown = m->untracked = m->overflow = 0;
		m->area_sum = m->prefix_area_sum = 0;
		m->lmin = ~0u;
		m->sk_frames = m->sk_entries = m->sk_captures = m->sk_mismatch = m->sk_replayed = 0;
		m->sk_unreplayable = m->sk_fallback = m->sk_invalid = m->sk_early = m->sk_cow = 0;
		m->sk_cow_px = 0;
		m->sk_lazy = m->sk_lazy_never = m->sk_lazy_late = 0;
		m->sk_lazy_px = m->sk_lazy_never_px = 0;
		memset(m->sk_cause, 0, sizeof(m->sk_cause));
		m->sk_area = 0;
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
		if (m->nlazy != 0) {
			memo_needed(e, m, MEMO_W_DRAW);         /* (glmemolazy: whatever it does, nothing waits) */
		}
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
		m->raw[slot][0] = (uint32_t)a;
		m->raw[slot][1] = (uint32_t)b;
		m->raw[slot][2] = (uint32_t)c;
		m->raw[slot][3] = (uint32_t)d;
		m->raw_known |= 1ull << slot;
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
	memcpy(m->raw[MEMO_VATTR + index], x, sizeof(x));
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
	if (location >= MEMO_LOCATIONS || values == NULL || bytes > 4096 || !(m->uset[p] >> location & 1)) {
		memo_program_writing(e, m, p);  /* (a location the records did not have: they are drawn first) */
	}
	if (location >= MEMO_LOCATIONS || values == NULL || bytes > 4096) {
		m->ubad[p] = 1;
		return;
	}
	v = memo_bytes(memo_mix(kind, (uint64_t)location), values, bytes);
	m->uhash[p] ^= m->uent[p][location] ^ v;
	m->uent[p][location] = v;
	if (m->uval != NULL) {
		/* (glmemo=2) the value itself, for records and for putting it back after one */
		struct memo_uval *u = m->uval[p][location];

		if (u == NULL || u->cap < bytes) {
			struct memo_uval *grown = realloc(u, sizeof(*u) + bytes);

			if (grown == NULL) {
				m->ubad[p] = 1;
				return;
			}
			u = grown;
			u->cap = (uint16_t)bytes;
			m->uval[p][location] = u;
		}
		u->kind = (uint16_t)kind;
		u->bytes = (uint16_t)bytes;
		u->loc = (uint16_t)location;
		memcpy(u->data, values, bytes);
		m->uset[p] |= 1u << location;
	}
}

/* glLinkProgram (its uniforms start over) and glDeleteProgram (the name may come back) */
static void
memo_program(struct eagl *e, GLuint program)
{
	struct memo *m = memo_get(e);

	if (m != NULL && program < MEMO_PROGRAMS) {
		memo_program_writing(e, m, program);    /* (before the link: called ahead of it) */
		memset(m->uent[program], 0, sizeof(m->uent[program]));
		m->uhash[program] = 0;
		m->ubad[program] = 0;
		m->uset[program] = 0;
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
	if (i >= 4 && t->par[i] != (uint16_t)(i == 7 ? memo_mix(pname, bits) : bits)) {
		memo_writing(e, m, t, MEMO_W_PARAM);      /* (filters and wraps: set by the replay itself) */
	}
	t->par[i] = (uint16_t)(i == 7 ? memo_mix(pname, bits) : bits);
}

static void
memo_mipmap(struct eagl *e, GLenum target)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;

	if (m != NULL && (t = memo_bound(m, e, target, 0x1550)) != NULL) {
		memo_writing(e, m, t, MEMO_W_UPLOAD);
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
	if (level == 0 && m->nlazy != 0 && t->lazy == memo_now(m)) {
		memo_prune(m, t->name);      /* (glmemolazy: made anew - what was put off for it is never seen) */
	}
	memo_writing(e, m, t, MEMO_W_UPLOAD);
	h = memo_mix(memo_mix(0xf2e5u, ((uint64_t)(uint32_t)width << 32) | (uint32_t)height),
	    ((uint64_t)(uint32_t)internal << 32) ^ ((uint64_t)format << 16) ^ type);
	if (level == 0) {
		t->w = (uint16_t)(width > 0 && width < 65536 ? width : 0);
		t->h = (uint16_t)(height > 0 && height < 65536 ? height : 0);
		t->ifmt = internal_format((GLenum)internal, format);
		t->fmt = format;
		t->type = type;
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
	memo_writing(e, m, t, MEMO_W_UPLOAD);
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
	memo_writing(e, m, t, MEMO_W_UPLOAD);
	h = memo_mix(memo_mix(0xc0e5u, internal), ((uint64_t)(uint32_t)width << 32) | (uint32_t)height);
	h = data != NULL && !(m->buffers & 4) && size > 0 && size <= (16 << 20) ? memo_bytes(h, data, (size_t)size) :
	    memo_mix(h, memo_unique(m));
	if (level == 0) {
		t->w = (uint16_t)(width > 0 && width < 65536 ? width : 0);
		t->h = (uint16_t)(height > 0 && height < 65536 ? height : 0);
		t->ifmt = 0;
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
	memo_writing(e, m, t, MEMO_W_UPLOAD);
	from = e->framebuffer != 0 && e->colour != 0 ? memo_tex(m, e->colour) : NULL;
	if (from != NULL && m->nlazy != 0 && from->lazy == memo_now(m)) {
		memo_needed(e, m, MEMO_W_DRAW);         /* (glmemolazy: draws into what is copied from wait) */
	}
	memo_sampled(m, from);
	h = memo_mix(memo_mix(whole ? 0xc0b1u : 0xc0b2u, (uint64_t)level), ((uint64_t)(uint32_t)x0 << 32) | (uint32_t)y0);
	h = memo_mix(memo_mix(h, ((uint64_t)(uint32_t)x << 32) | (uint32_t)y), ((uint64_t)(uint32_t)width << 32) | (uint32_t)height);
	h = memo_mix(h, memo_ctid(m, from));
	if (whole && level == 0) {
		t->w = (uint16_t)(width > 0 && width < 65536 ? width : 0);
		t->h = (uint16_t)(height > 0 && height < 65536 ? height : 0);
		t->ifmt = 0;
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
		memo_writing(e, m, t, MEMO_W_IOSURFACE);
		t->ctid = memo_unique(m);
	}
}

static void
memo_tex_delete(struct eagl *e, GLuint texture)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;

	if (m != NULL && texture != 0 && (t = memo_tex(m, texture)) != NULL) {
		if (m->nlazy != 0 && t->lazy == memo_now(m)) {
			memo_prune(m, t->name);      /* (glmemolazy) */
		}
		memo_writing(e, m, t, MEMO_W_DELETE);
		memset(t, 0, sizeof(*t));
		t->used = 2;
	}
	if (m != NULL && texture != 0 && texture == m->cache_tex) {
		m->cache_tex = 0;               /* (glmemo=2: the cache's name, deleted by someone else) */
		memo_invalidate(m);
	}
}

/* -texImageIOSurface / -attachImage: the texture is an IOSurface's now */
static void
memo_surface(struct eagl *e, GLuint texture, bool shared, GLsizei width, GLsizei height)
{
	struct memo *m = memo_get(e);
	struct memo_tex *t;

	if (m != NULL && (t = memo_tex(m, texture)) != NULL) {
		memo_writing(e, m, t, MEMO_W_IOSURFACE);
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
	bool memo_skip = memo_on && memo_clear(e, mask);       /* lavender: patch_memo.py (glmemo=2: a cached clear) */
''')
sub('''	if (e->colour != 0) {
		/* what is about to be cleared may be what the next draw reads: see reads_what_it_writes() */
		e->unclear = mask;
''', '''	if (memo_skip) {
		/* (patch_memo.py: in the cached prefix of a display frame - not made) */
	} else if (e->colour != 0) {
		/* what is about to be cleared may be what the next draw reads: see reads_what_it_writes() */
		e->unclear = mask;
		e->unclear_whole = memo_on ? memo_clear_whole(e) : 0;       /* (glmemolazy) */
''')
sub('''	if (e->unclear == 0) {
		return;
	}
	boxed = glIsEnabled(GL_SCISSOR_TEST);
''', '''	if (e->unclear == 0) {
		return;
	}
	if (e->unclear_whole != 0) {
		/* lavender (patch_memo.py, glmemolazy): all of a texture is cleared - draws put off for it are never seen */
		GLuint whole = e->unclear_whole;

		e->unclear_whole = 0;
		memo_cleared(e, whole);
	}
	boxed = glIsEnabled(GL_SCISSOR_TEST);
''')
sub('''	if (e->unclear != 0 && reads_what_it_writes(e)) {
		e->unclear = 0;
''', '''	if (e->unclear != 0 && reads_what_it_writes(e)) {
		e->unclear = 0;
		e->unclear_whole = 0;           /* lavender (patch_memo.py): the clear is not made */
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
	bool memo_skip = memo_on && memo_draw(e, mode, first, count, 0, NULL);  /* lavender: patch_memo.py */
''')
sub('''	if (group_draw_begin(e, enabled)) {
		glDrawArrays(mode, first, count);
''', '''	if (memo_skip) {
		memo_skipped(e);        /* (patch_memo.py: in the cached prefix - what the draw path does besides drawing) */
	} else if (group_draw_begin(e, enabled)) {
		glDrawArrays(mode, first, count);
''')
sub('''	EAGL_ENTER(e, 0x220);
	drawing(e);
	count_spans(e, mode, count);
''', '''	EAGL_ENTER(e, 0x220);
	drawing(e);
	count_spans(e, mode, count);
	bool memo_skip = memo_on && memo_draw(e, mode, 0, count, type, indices);        /* lavender: patch_memo.py */
''')
sub('''	if (group_draw_begin(e, enabled)) {
		glDrawElements(mode, count, type, indices);
''', '''	if (memo_skip) {
		memo_skipped(e);        /* (patch_memo.py: in the cached prefix - what the draw path does besides drawing) */
	} else if (group_draw_begin(e, enabled)) {
		glDrawElements(mode, count, type, indices);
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
	if (memo_on) {
		memo_program(e, program);       /* lavender: patch_memo.py (before: records that use it are drawn first) */
	}
	glLinkProgram(program);
''')
# glmemo=2: eagl's own writes into textures a record left out may sample - the records first (memo_tex_writing())
sub('''	if (image->shared) {
		return;
	}
	uint32_t seed_before = IOSurfaceGetSeed(surface);''', '''	if (image->shared) {
		return;
	}
	if (memo_on) {
		memo_tex_writing(e, image->texture, MEMO_W_IOSURFACE);  /* lavender: patch_memo.py */
	}
	uint32_t seed_before = IOSurfaceGetSeed(surface);''')
sub('''	glGetIntegerv(GL_TEXTURE_BINDING_2D, &texture);
	if (target != GL_TEXTURE_2D || texture == 0 || (image = image_new(e, (GLuint)texture, surface)) == NULL) {''', '''	glGetIntegerv(GL_TEXTURE_BINDING_2D, &texture);
	if (memo_on) {
		memo_tex_writing(e, (GLuint)texture, MEMO_W_IOSURFACE);        /* lavender: patch_memo.py */
	}
	if (target != GL_TEXTURE_2D || texture == 0 || (image = image_new(e, (GLuint)texture, surface)) == NULL) {''')
sub('''	pixels = IOSurfaceGetPixelFormat(surface);
''', '''	if (memo_on) {
		memo_tex_writing(e, (GLuint)texture, MEMO_W_IOSURFACE);        /* lavender: patch_memo.py */
	}
	pixels = IOSurfaceGetPixelFormat(surface);
''')
sub('''	g->state = GROUP_NONE;
	group_flattened++;
''', '''	if (memo_on) {
		memo_tex_writing(e, texture, MEMO_W_DRAW);      /* lavender: patch_memo.py (copied first if records sample it) */
	}
	g->state = GROUP_NONE;
	group_flattened++;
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
		memo_surface(e, image->texture, image->shared, image->width, image->height);    /* lavender: patch_memo.py */
	}
	if (attached++ < 24) {
''')
sub('''		redwood_gl_destroy(e->gl);
		free(e);
''', '''		redwood_gl_destroy(e->gl);
		memo_free(e);                   /* lavender: patch_memo.py */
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
#define EAGL_HOOK_glReadPixels(e_, ...)         do { if (memo_on) memo_reads((e_)); } while (0)      /* (glmemolazy) */
#define EAGL_HOOK_glDeleteBuffers(...)          ((void)0)
#define EAGL_HOOK_glLabelObject(...)            ((void)0)       /* (glLabelObjectEXT: a name for a debugger) */
#define EAGL_HOOK_glObjectLabel(...)            ((void)0)
#define EAGL_HOOK_glObjectPtrLabel(...)         ((void)0)

#undef glBindTexture                    /* lavender: patch_canvas.py */
''')

# ---- the boot-arg ------------------------------------------------------------------------------------
sub('''		pace_lines = strstr(arguments, "glpace=1") != NULL;     /* lavender: patch_pace.py */
''', '''		pace_lines = strstr(arguments, "glpace=1") != NULL;     /* lavender: patch_pace.py */
		memo_on = strstr(arguments, "glmemo=0") != NULL ? 0 : strstr(arguments, "glmemo=1") != NULL ? 1 : 2;     /* lavender: patch_memo.py */
		memo_lazy = strstr(arguments, "glmemolazy=0") == NULL;
		if (memo_on) {
			say("redwood-gl: glmemo=%d: draw signatures and the display frames' common start, a line a second (%s)''' + NL + '''",
			    memo_on, memo_on == 2 ? "the cached start of display frames is not drawn" : "nothing changes");
		}
''')
open(path, 'w', newline='\n').write(s)
print('ok')
