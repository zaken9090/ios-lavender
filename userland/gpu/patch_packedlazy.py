"""lavender: a packed camera surface's texture is made when it is drawn (eagl.c).

patch_packedattach.py lets CoreAnimation attach a packed 10-bit camera surface to a texture: the stand-in turns the
surface's 8-bit picture into BGRA (7-11 ms) and fills a new 8 MB texture with it (13-64 ms). CoreAnimation does
that four times at every switch into Video, Slo-mo or Time-lapse, once for each of the new session's first
pictures while Camera's blurred snapshot fades - and never draws one of them: the full call trace of a switch
(run q22e32) has each of those textures bound once, for the attach, and in no draw, framebuffer or delete after.
What it needs is the answer "attached" (refused, it drops the snapshot at once: patch_packedattach.py). The four
frames took 31 ms each instead of 17 (the worst 68), in the middle of the fade.

Now the attach only notes the texture and the surface's id (no reference: the camera gets its buffers back) and
answers as before; the picture is made if the texture is bound for a draw or put into a framebuffer. A texture
deleted, attached again or given other contents is forgotten. Boot-arg glpackedlazy=0: at once, as before. The
log says "... its picture is made if it is drawn (N put off so far, M made, R made again)".

Made again: to OpenGL ES such a texture is the surface's memory, so CoreAnimation attaches it once and draws it
again after the camera has written its next picture there. It does so whenever it composes the camera layer
itself (under 20 nits with the luma boost, see patch_lumaboost.py: a dozen pictures out of four or five surfaces
in the 0.4 s of a mode's fade); the copy made at the first draw showed the session's first pictures over and
over. A texture that has its picture is kept in the list with the surface's seed; drawn with another seed (looked
at once a frame), its contents are replaced in place ("made again at its draw": 10-12 times in four switches, run
q22e81).

usage: python patch_packedlazy.py EAGL_C   (after patch_packedattach.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


# the draw path and the texture calls come before the attach code
sub('''static void
my_glDrawArrays(void *context, GLenum mode, GLint first, GLsizei count)
{''', '''/*
 * lavender (patch_packedlazy.py): packed camera surfaces attached to textures that have no picture yet; it is made
 * when one of them is drawn (packed_due()), which CoreAnimation mostly never does
 */
static unsigned packed_waiting;
static void packed_due(struct eagl *e, GLuint only);
static void packed_forget(GLuint texture);

static void
my_glDrawArrays(void *context, GLenum mode, GLint first, GLsizei count)
{''')

sub('''	drawing(e);
	count_spans(e, mode, count);''', '''	drawing(e);
	if (packed_waiting != 0) {
		packed_due(e, 0);               /* lavender: patch_packedlazy.py */
	}
	count_spans(e, mode, count);''', 2)

sub('''		image_forget(e, textures[i]);
		vblur_forget(e, textures[i]);''', '''		image_forget(e, textures[i]);
		if (packed_waiting != 0) {
			packed_forget(textures[i]);     /* lavender: patch_packedlazy.py */
		}
		vblur_forget(e, textures[i]);''')

sub('''	clear_now(e);
	if (target == GL_TEXTURE_2D && e->unit < 8) {
		group_forget(e, e->bound[e->unit]);
	}
	uint64_t began = slow_calls_us != 0 ? now_us() : 0;''', '''	clear_now(e);
	if (target == GL_TEXTURE_2D && e->unit < 8) {
		group_forget(e, e->bound[e->unit]);
		if (packed_waiting != 0) {
			packed_forget(e->bound[e->unit]);       /* lavender (patch_packedlazy.py): other contents now */
		}
	}
	uint64_t began = slow_calls_us != 0 ? now_us() : 0;''')

sub('''		eagl_trace("glFramebufferTexture2D(%#x, %#x, %#x, %u, %d)@NL@", target, attachment, to, texture, level);
	}
	glFramebufferTexture2D(target, attachment, to, texture, level);'''.replace('@NL@', NL),
    '''		eagl_trace("glFramebufferTexture2D(%#x, %#x, %#x, %u, %d)@NL@", target, attachment, to, texture, level);
	}
	if (packed_waiting != 0 && texture != 0) {
		packed_due(e, texture);         /* lavender: patch_packedlazy.py */
	}
	glFramebufferTexture2D(target, attachment, to, texture, level);'''.replace('@NL@', NL))

# the boot-arg
sub('''static int packed_on = 1;               /* lavender: boot-arg glpacked=0 - packed camera surfaces refused (patch_packedattach.py) */''',
    '''static int packed_on = 1;               /* lavender: boot-arg glpacked=0 - packed camera surfaces refused (patch_packedattach.py) */
static int packed_lazy = 1;             /* lavender: boot-arg glpackedlazy=0 - their pictures made at the attach (patch_packedlazy.py) */''')
sub('''		packed_on = strstr(arguments, "glpacked=0") == NULL;            /* lavender: patch_packedattach.py */''',
    '''		packed_on = strstr(arguments, "glpacked=0") == NULL;            /* lavender: patch_packedattach.py */
		packed_lazy = strstr(arguments, "glpackedlazy=0") == NULL;      /* lavender: patch_packedlazy.py */''')

# what made the picture at the attach is now packed_fill(); packed_attach() puts it off
sub('''static bool
packed_attach(GLint texture, IOSurfaceRef surface, BOOL inverted)
{
	static unsigned said;
	int32_t one = 1, id = 0;''', '''static bool packed_again;               /* lavender (patch_packedlazy.py): the texture has its memory: new contents only */

static bool
packed_fill(GLint texture, IOSurfaceRef surface, BOOL inverted)
{
	static unsigned said;
	int32_t one = 1, id = 0;''')

sub('''			glTexImage2D(GL_TEXTURE_2D, 0, (GLint)internal_format(GL_BGRA, GL_BGRA), (GLsizei)w, (GLsizei)h, 0, GL_BGRA,
			    GL_UNSIGNED_BYTE, out);
			glPixelStorei(GL_UNPACK_ROW_LENGTH, row_length);''', '''			if (packed_again) {
				glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, (GLsizei)w, (GLsizei)h, GL_BGRA, GL_UNSIGNED_BYTE, out);
			} else {
				glTexImage2D(GL_TEXTURE_2D, 0, (GLint)internal_format(GL_BGRA, GL_BGRA), (GLsizei)w, (GLsizei)h, 0, GL_BGRA,
				    GL_UNSIGNED_BYTE, out);
			}
			glPixelStorei(GL_UNPACK_ROW_LENGTH, row_length);''')

sub('''/* (the "image" is the target, GL_TEXTURE_2D, and means the texture bound to it) */
static BOOL
my_attachImage(''', '''/*
 * lavender (patch_packedlazy.py): the textures of packed camera surfaces. The surface by its id: a reference would
 * keep the camera's buffer from going back to its pool. A texture that has its picture stays here: to OpenGL ES it
 * is the surface's memory, so CoreAnimation attaches once and draws it again after the camera has written the next
 * picture there; the surface's seed says so.
 */
#define PACKED_N 16
static struct packed_wait {
	GLuint texture;
	uint32_t surface;
	BOOL inverted;
	struct eagl *e;                 /* the context it was attached in: texture names are a context's own */
	bool made;                      /* it has a picture: the surface's of seed `seed` */
	uint32_t seed;
	unsigned looked;                /* the frame its seed was last looked at */
} packed_wait[PACKED_N];
static struct eagl *packed_e;           /* the context of the attach in hand */
static unsigned packed_put_off, packed_made, packed_remade;

static void
packed_forget(GLuint texture)
{
	for (unsigned i = 0; texture != 0 && i < PACKED_N; i++) {
		if (packed_wait[i].texture == texture) {
			packed_wait[i].texture = 0;
			packed_waiting--;
		}
	}
}

/* the pictures of those bound for a draw (only == 0), or of the one named */
static void
packed_due(struct eagl *e, GLuint only)
{
	for (unsigned i = 0; i < PACKED_N && packed_waiting != 0; i++) {
		const struct packed_wait w = packed_wait[i];
		bool used = w.texture != 0 && w.texture == only;
		IOSurfaceRef surface;
		GLint was = 0;
		uint32_t seed;

		for (unsigned unit = 0; only == 0 && w.texture != 0 && !used && unit < 8; unit++) {
			used = e->bound[unit] == w.texture;
		}
		if (!used) {
			continue;
		}
		if (w.e != e) {
			static unsigned told;

			if (told++ < 8) {
				say("redwood-gl: texture %u is drawn in context %p; the packed IOSurface %u was attached to that name in "
				    "context %p: not this one@NL@", w.texture, (void *)e, w.surface, (void *)w.e);
			}
			continue;
		}
		if (w.made && w.looked == e->frames + 1) {
			continue;                       /* (looked at in this frame already) */
		}
		packed_wait[i].looked = e->frames + 1;
		surface = IOSurfaceLookup(w.surface);
		if (surface == NULL) {
			static unsigned told;

			if (!w.made && told++ < 8) {
				say("redwood-gl: texture %u is drawn, the packed IOSurface %u it was attached to is gone: no picture@NL@",
				    w.texture, w.surface);
			}
			packed_wait[i].texture = 0;
			packed_waiting--;
			continue;
		}
		seed = IOSurfaceGetSeed(surface);       /* (before the picture is read: one written meanwhile is seen next time) */
		if (w.made && seed == w.seed) {
			CFRelease(surface);
			continue;
		}
		glGetIntegerv(GL_TEXTURE_BINDING_2D, &was);
		(glBindTexture)(GL_TEXTURE_2D, w.texture);
		if (memo_on) {
			memo_tex_writing(e, w.texture, MEMO_W_IOSURFACE);
		}
		packed_again = w.made;
		if (packed_fill((GLint)w.texture, surface, w.inverted)) {
			packed_wait[i].made = true;
			packed_wait[i].seed = seed;
		} else {
			packed_wait[i].texture = 0;     /* (it said why not) */
			packed_waiting--;
		}
		packed_again = false;
		(glBindTexture)(GL_TEXTURE_2D, (GLuint)was);
		CFRelease(surface);
		if (w.made) {
			if (packed_remade++ < 12) {
				say("redwood-gl: texture %u made again at its draw: IOSurface %u has a new picture (seed %u, was %u)@NL@",
				    w.texture, w.surface, seed, w.seed);
			}
		} else if (packed_made++ < 8) {
			say("redwood-gl: texture %u made at its draw: program %u, into framebuffer %u (texture %u), unit %u active@NL@",
			    w.texture, e->program, e->framebuffer, e->colour, e->unit);
		}
	}
}

/* true: attached (the surface names an 8-bit picture of its size; the texture gets it when it is drawn) */
static bool
packed_attach(GLint texture, IOSurfaceRef surface, BOOL inverted)
{
	static unsigned said, next;
	int32_t one = 1, id = 0;
	CFNumberRef ask;
	CFTypeRef v;
	IOSurfaceRef twin;
	bool fits;
	unsigned at;

	packed_forget((GLuint)texture);
	if (!packed_lazy) {
		return packed_fill(texture, surface, inverted);
	}
	ask = CFNumberCreate(NULL, kCFNumberSInt32Type, &one);
	if (ask != NULL) {
		IOSurfaceSetValue(surface, CFSTR("lv-twin-ask"), ask);
		CFRelease(ask);
	}
	v = IOSurfaceCopyValue(surface, CFSTR("lv-twin"));
	if (v != NULL && CFGetTypeID(v) == CFNumberGetTypeID()) {
		CFNumberGetValue((CFNumberRef)v, kCFNumberSInt32Type, &id);
	}
	if (v != NULL) {
		CFRelease(v);
	}
	twin = id != 0 ? IOSurfaceLookup((uint32_t)id) : NULL;
	fits = twin != NULL && IOSurfaceGetPlaneCount(twin) == 2 && IOSurfaceGetWidth(twin) == IOSurfaceGetWidth(surface) &&
	    IOSurfaceGetHeight(twin) == IOSurfaceGetHeight(surface);
	if (twin != NULL) {
		CFRelease(twin);
	}
	if (!fits) {
		return packed_fill(texture, surface, inverted);         /* (says why not) */
	}
	for (at = 0; at < PACKED_N && packed_wait[at].texture != 0; at++) {
	}
	if (at == PACKED_N) {
		at = next++ % PACKED_N;         /* (one makes room: one that has its picture, the longest not drawn, if any) */
		for (unsigned i = 0; i < PACKED_N; i++) {
			if (packed_wait[i].made && (!packed_wait[at].made || packed_wait[i].looked < packed_wait[at].looked)) {
				at = i;
			}
		}
	} else {
		packed_waiting++;
	}
	packed_wait[at] = (struct packed_wait){ (GLuint)texture, IOSurfaceGetID(surface), inverted, packed_e, false, 0, 0 };
	packed_put_off++;
	if (said++ < 8 || packed_put_off % 64 == 0) {
		say("redwood-gl: -attachImage: texture %d is packed IOSurface %u: its picture is made if it is drawn (%u put off so "
		    "far, %u made, %u made again)@NL@", texture, IOSurfaceGetID(surface), packed_put_off, packed_made, packed_remade);
	}
	return true;
}

/* (the "image" is the target, GL_TEXTURE_2D, and means the texture bound to it) */
static BOOL
my_attachImage('''.replace('@NL@', NL))

# the attach tells which context it is in
sub('''	if (packed_on && target == GL_TEXTURE_2D && texture != 0 && (pixels == 0x70343230 || pixels == 0x70663230) &&
	    packed_attach(texture, surface, inverted)) {''',
    '''	packed_e = e;                           /* lavender: patch_packedlazy.py */
	if (packed_on && target == GL_TEXTURE_2D && texture != 0 && (pixels == 0x70343230 || pixels == 0x70663230) &&
	    packed_attach(texture, surface, inverted)) {''')

open(path, 'w', newline='\n').write(s)
print('ok')
