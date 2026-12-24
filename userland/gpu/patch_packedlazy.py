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
log says "... its picture is made if it is drawn (N put off so far, M made)".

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
	int32_t one = 1, id = 0;''', '''static bool
packed_fill(GLint texture, IOSurfaceRef surface, BOOL inverted)
{
	static unsigned said;
	int32_t one = 1, id = 0;''')

sub('''/* (the "image" is the target, GL_TEXTURE_2D, and means the texture bound to it) */
static BOOL
my_attachImage(''', '''/*
 * lavender (patch_packedlazy.py): the textures whose pictures are put off. The surface by its id: a reference would
 * keep the camera's buffer from going back to its pool.
 */
static struct packed_wait {
	GLuint texture;
	uint32_t surface;
	BOOL inverted;
	struct eagl *e;                 /* the context it was attached in: texture names are a context's own */
} packed_wait[8];
static struct eagl *packed_e;           /* the context of the attach in hand */
static unsigned packed_put_off, packed_made;

static void
packed_forget(GLuint texture)
{
	for (unsigned i = 0; texture != 0 && i < 8; i++) {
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
	for (unsigned i = 0; i < 8 && packed_waiting != 0; i++) {
		const struct packed_wait w = packed_wait[i];
		bool used = w.texture != 0 && w.texture == only;
		IOSurfaceRef surface;
		GLint was = 0;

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
		packed_wait[i].texture = 0;
		packed_waiting--;
		surface = IOSurfaceLookup(w.surface);
		if (surface == NULL) {
			say("redwood-gl: texture %u is drawn, the packed IOSurface %u it was attached to is gone: no picture@NL@", w.texture,
			    w.surface);
			continue;
		}
		glGetIntegerv(GL_TEXTURE_BINDING_2D, &was);
		(glBindTexture)(GL_TEXTURE_2D, w.texture);
		if (memo_on) {
			memo_tex_writing(e, w.texture, MEMO_W_IOSURFACE);
		}
		(void)packed_fill((GLint)w.texture, surface, w.inverted);
		(glBindTexture)(GL_TEXTURE_2D, (GLuint)was);
		CFRelease(surface);
		if (packed_made++ < 8) {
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
	for (at = 0; at < 8 && packed_wait[at].texture != 0; at++) {
	}
	if (at == 8) {
		at = next++ % 8;                /* (one that was never drawn makes room) */
	} else {
		packed_waiting++;
	}
	packed_wait[at] = (struct packed_wait){ (GLuint)texture, IOSurfaceGetID(surface), inverted, packed_e };
	packed_put_off++;
	if (said++ < 8 || packed_put_off % 64 == 0) {
		say("redwood-gl: -attachImage: texture %d is packed IOSurface %u: its picture is made if it is drawn (%u put off so "
		    "far, %u made)@NL@", texture, IOSurfaceGetID(surface), packed_put_off, packed_made);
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
