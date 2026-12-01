"""lavender: the canvas is the scanout surface - no copy out at a frame's end (eagl.c, boot-arg glscan=2 / glscan=3).

Until now CoreAnimation drew a display frame into one texture, the canvas (patch_canvas.py), and at the frame's
end the GPU copied the canvas into one of four scanout surfaces the panel was not showing (patch_scanout.py):
a whole screen read and written every frame (~22 MB, ~1 GB/s at 44 fps). The home screen waits on memory
(load test: Gold clock -18 % = fps -2 %, a memory hog on Silver = fps -40..60 %), so that copy is worth removing.

glscan=2: the canvas takes turns among the four scanout surfaces themselves. When a display frame begins, a
scanout surface the display does not hold becomes the canvas (every framebuffer and texture unit that had the
canvas gets the new one), and the frame is shown from it (IOSurface value "lv-show", as before) - nothing is
copied at the end. The new canvas does not hold the last frame. It needs it only if the frame's first draw
into it does not cover the whole screen: glmemo's own test (a full colour clear, or a draw with blending off
over the whole target - "base-free", every home frame is) decides at that first draw; otherwise the last frame
is copied in (the copy patch_canvas.py had removed, now only in those frames). With glmemo=0 every frame copies.
The scanout surfaces are linear here: CoreAnimation's draws lose UBWC (the canvas was compressed).

glscan=3: the same with compressed scanout surfaces - Mesa imports the surface's memory with the a5xx UBWC
layout (osmesa-ubwc-scanout.patch: flags first, then TILE5_3 colour; the MDSS RGBA8888_UBWC layout), the
surface carries the value "lv-ubwc" and the kernel (xnu 1219, mk_scanubwc.py) has VIG0 fetch it as UBWC.
Needs kernel 1219; screenshots (lv:shot) of a UBWC frame need its shot path.

Line a second (with frames): "redwood-gl: scan direct: N frames, K without the last frame (base-free), C with
it copied in, H drawn where it was shown (all four held)".

usage: python patch_scandirect.py EAGL_C   (after patch_xr.py: last of eagl.c's in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


# ---- state, forward declarations
sub('''static int scan_last = -1;
static unsigned scan_copies, scan_none;
''', '''static int scan_last = -1;
static unsigned scan_copies, scan_none;

/* lavender (patch_scandirect.py): glscan=2 - the canvas is a scanout surface (1), glscan=3 - compressed (2) */
static int scan_direct;
static int scan_cur = -1;                       /* the scanout surface that is the canvas now */
static GLuint scan_pend;                        /* the last frame, until the new canvas has it or needs it not */
static unsigned scan_dframes, scan_kept, scan_copied, scan_held, scan_fbfix;
static unsigned scan_gen;                       /* turns of the canvas so far */
static void scan_resolve(struct eagl *e, bool covers);
static bool scan_shown(struct eagl *e, struct image *image);
static void memo_canvas_moved(struct eagl *e, GLuint from, GLuint to);
extern void *OSMesaGetProcAddress(const char *name);
extern void glGetBooleanv(GLenum pname, GLboolean *data);
''')

# ---- boot-arg
sub('''		scan_on = strstr(arguments, "glscan=0") == NULL;''', '''		scan_on = strstr(arguments, "glscan=0") == NULL;
		scan_direct = strstr(arguments, "glscan=3") != NULL ? 2 : strstr(arguments, "glscan=2") != NULL ? 1 : 0;   /* patch_scandirect.py */''')

# ---- scan_make: compressed scanout surfaces (glscan=3)
sub('''	scan_number(d, kIOSurfaceWidth, (long)IOSurfaceGetWidth(like));
	scan_number(d, kIOSurfaceHeight, (long)IOSurfaceGetHeight(like));
	scan_number(d, kIOSurfaceBytesPerElement, (long)IOSurfaceGetBytesPerElement(like));
	scan_number(d, kIOSurfaceBytesPerRow, (long)IOSurfaceGetBytesPerRow(like));
	scan_number(d, kIOSurfaceAllocSize, (long)IOSurfaceGetAllocSize(like));
	scan_number(d, kIOSurfacePixelFormat, (long)IOSurfaceGetPixelFormat(like));
	scans[i].surface = IOSurfaceCreate(d);
	CFRelease(d);
	if (scans[i].surface == NULL) {
		return false;
	}
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
	glGenTextures(1, &scans[i].texture);
	glBindTexture(GL_TEXTURE_2D, scans[i].texture);
	ok = redwood_gl_surface_texture(e->gl, IOSurfaceGetID(scans[i].surface));''', '''	/*
	 * lavender (patch_scandirect.py, glscan=3): compressed - the a5xx UBWC layout, which is MDSS's
	 * RGBA8888_UBWC: flags (1 byte per 16x4 block, pitch align(ceil(w/16), 64), rows align(ceil(h/4), 16),
	 * 4K-aligned) first, then the TILE5_3 colour (pitch align(w, 64) * 4, rows align(h, 16)).
	 */
	size_t w = IOSurfaceGetWidth(like), h = IOSurfaceGetHeight(like);
	size_t flag_size = ((((w + 15) / 16 + 63) & ~(size_t)63) * ((((h + 3) / 4) + 15) & ~(size_t)15) + 4095) & ~(size_t)4095;
	size_t ubwc_size = flag_size + ((w + 63) & ~(size_t)63) * 4 * ((h + 15) & ~(size_t)15);
	bool ubwc = scan_direct == 2;

	scan_number(d, kIOSurfaceWidth, (long)w);
	scan_number(d, kIOSurfaceHeight, (long)h);
	scan_number(d, kIOSurfaceBytesPerElement, (long)IOSurfaceGetBytesPerElement(like));
	scan_number(d, kIOSurfaceBytesPerRow, (long)IOSurfaceGetBytesPerRow(like));
	scan_number(d, kIOSurfaceAllocSize, ubwc && ubwc_size > IOSurfaceGetAllocSize(like) ? (long)ubwc_size : (long)IOSurfaceGetAllocSize(like));
	scan_number(d, kIOSurfacePixelFormat, (long)IOSurfaceGetPixelFormat(like));
	scans[i].surface = IOSurfaceCreate(d);
	CFRelease(d);
	if (scans[i].surface == NULL) {
		return false;
	}
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &bound);
	glGenTextures(1, &scans[i].texture);
	glBindTexture(GL_TEXTURE_2D, scans[i].texture);
	if (ubwc) {
		static void (*image_target)(unsigned target, void *image);
		int32_t one = 1;
		CFNumberRef n = CFNumberCreate(NULL, kCFNumberSInt32Type, &one);

		/* the flags as the vendor blob leaves new ones (0xff), by the CPU; then the memory as a UBWC texture */
		if (IOSurfaceGetAllocSize(scans[i].surface) >= ubwc_size && IOSurfaceLock(scans[i].surface, 0, NULL) == 0) {
			memset(IOSurfaceGetBaseAddress(scans[i].surface), 0xff, flag_size);
			IOSurfaceUnlock(scans[i].surface, 0, NULL);
		}
		if (n != NULL) {
			IOSurfaceSetValue(scans[i].surface, CFSTR("lv-ubwc"), n);
			CFRelease(n);
		}
		if (image_target == NULL) {
			image_target = (void (*)(unsigned, void *))OSMesaGetProcAddress("glEGLImageTargetTexture2DOES");
		}
		while (glGetError() != 0) {
		}
		ok = image_target != NULL && IOSurfaceGetAllocSize(scans[i].surface) >= ubwc_size;
		if (ok) {
			/* (bit 32 of the image: the surface's memory in the UBWC layout - osmesa-ubwc-scanout.patch) */
			image_target(GL_TEXTURE_2D, (void *)(uintptr_t)((uint64_t)IOSurfaceGetID(scans[i].surface) | 1ull << 32));
			ok = glGetError() == 0;
		}
		say("redwood-gl: scanout surface %u (%zux%zu, %zu bytes): %s''' + NL + '''", IOSurfaceGetID(scans[i].surface), w, h,
		    (size_t)IOSurfaceGetAllocSize(scans[i].surface), ok ? "compressed (UBWC), the canvas draws into it" : "no UBWC texture of it");
	} else
	ok = redwood_gl_surface_texture(e->gl, IOSurfaceGetID(scans[i].surface));''')

# ---- scan_pick (the copy out): with the canvas as the scanout surface, never a scanout surface for another target
sub('''	if (!scan_on || image->surface == NULL || image->width < 800 || image->height < 1700 || !lv_pool_surface(image->surface)) {
		return 0;
	}''', '''	if (!scan_on || image->surface == NULL || image->width < 800 || image->height < 1700 || !lv_pool_surface(image->surface)) {
		return 0;
	}
	if (scan_direct) {
		/* (patch_scandirect.py: the scanout surfaces are canvases - a display frame not drawn on the canvas
		 * is copied into its own surface, which is shown as it is) */
		scan_name(image->surface, 0);
		return 0;
	}''')

# ---- frame end: the canvas is shown as it is
sub('''	image->drawn = false;
	if (image->mirror != 0) {
		GLint read = 0, draw = 0;
''', '''	image->drawn = false;
	if (image->mirror != 0 && scan_shown(e, image)) {
		/* lavender (patch_scandirect.py): the frame is in the scanout surface the canvas is: shown from there */
		if (IOSurfaceLock(surface, 0, NULL) == 0) {
			IOSurfaceUnlock(surface, 0, NULL);
		}
		return;
	}
	if (image->mirror != 0) {
		GLint read = 0, draw = 0;
''')

# ---- a display frame begins on the canvas: the next scanout surface becomes the canvas
sub('''	if (canvas_frame(e, image)) {
		e->last_display = image->texture;       /* lavender: patch_canvas.py - the canvas has the last frame */
		return;
	}''', '''	if (canvas_frame(e, image)) {
		e->last_display = image->texture;       /* lavender: patch_canvas.py - the canvas has the last frame */
		if (scan_direct) {
			scan_rotate(e, image);          /* lavender: patch_scandirect.py */
		}
		return;
	}''')

sub('''/*
 * lavender: CoreAnimation draws only the damage since the frame before and leaves the rest of the
 * surface as it is, but the display's two surfaces take turns: the rest is two frames old.''', r'''/*
 * lavender (patch_scandirect.py): framebuffers and texture units that have the canvas `from` get `to`.
 */
static void
scan_refb(struct eagl *e, GLuint from, GLuint to)
{
	GLint draw = 0;
	GLuint seen[17];
	unsigned n = 0;

	glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
	for (int i = -1; i < 16; i++) {
		GLuint fb = i < 0 ? (GLuint)draw : canvas_fb[i];
		GLint kind = 0, name = 0;
		bool dup = false;

		for (unsigned k = 0; k < n; k++) {
			dup |= seen[k] == fb;
		}
		if (fb == 0 || dup) {
			continue;
		}
		seen[n++] = fb;
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, fb);
		glGetFramebufferAttachmentParameteriv(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_FRAMEBUFFER_ATTACHMENT_OBJECT_TYPE, &kind);
		if (kind == GL_TEXTURE) {
			glGetFramebufferAttachmentParameteriv(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_FRAMEBUFFER_ATTACHMENT_OBJECT_NAME, &name);
			if ((GLuint)name == from) {
				(glFramebufferTexture2D)(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, to, 0);
			}
		}
	}
	glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
	for (unsigned u = 0; u < 8; u++) {
		if (e->bound[u] != 0 && canvas_map(e->bound[u]) == to) {
			glActiveTexture(0x84c0 + u);              /* GL_TEXTURE0 */
			(glBindTexture)(GL_TEXTURE_2D, to);
		}
	}
	glActiveTexture(0x84c0 + (e->unit < 8 ? e->unit : 0));
}

/* a display frame begins on the canvas: a scanout surface the display does not hold becomes the canvas */
static void
scan_rotate(struct eagl *e, struct image *image)
{
	static uint64_t said;
	uint64_t now = now_us(), t0 = now;
	GLuint from = canvas_tex;
	int pick = -1;

	if (canvas_tex == 0 || canvas_e != e || image->surface == NULL || image->width < 800 || image->height < 1700) {
		return;
	}
	for (int i = 0; i < 4; i++) {
		if (scans[i].surface == NULL && !scan_make(e, i, image->surface)) {
			say("redwood-gl: scan direct: no scanout surface %d - frames copied out as before''' + NL + '''", i);
			scan_direct = 0;
			return;
		}
	}
	do {
		for (int n = 1; n <= 4 && pick < 0; n++) {
			int i = (scan_cur + n + 4) % 4;

			if (i != scan_cur && !IOSurfaceIsInUse(scans[i].surface)) {
				pick = i;
			}
		}
		if (pick < 0) {
			usleep(500);
		}
	} while (pick < 0 && now_us() - t0 < 17000);
	scan_dframes++;
	if (now - said >= 1000000) {
		if (said != 0 && scan_dframes > 2) {
			say("redwood-gl: scan direct: %u frames, %u without the last frame (base-free), %u with it copied in, %u drawn where it was shown, %u framebuffers given the new canvas late''' + NL + '''",
			    scan_dframes, scan_kept, scan_copied, scan_held, scan_fbfix);
		}
		said = now;
		scan_dframes = scan_kept = scan_copied = scan_held = scan_fbfix = 0;
	}
	if (pick < 0) {
		scan_held++;            /* (all four held: drawn into the one the canvas is, seen as it is drawn) */
		return;
	}
	canvas_tex = scans[pick].texture;
	scan_cur = pick;
	scan_gen++;
	scan_refb(e, from, canvas_tex);
	if (memo_on) {
		memo_canvas_moved(e, from, canvas_tex);
	}
	scan_pend = from;
	if (!memo_on) {
		scan_resolve(e, false);         /* (nothing to tell whether the first draw covers all: the last frame in) */
	}
}

/* the first draw into the new canvas covers it all (no need of the last frame), or not: the last frame in now */
static void
scan_resolve(struct eagl *e, bool covers)
{
	GLuint from = scan_pend;
	GLboolean mask[4] = { 1, 1, 1, 1 };

	if (from == 0 || e == NULL) {
		return;
	}
	scan_pend = 0;
	if (covers) {
		scan_kept++;
		return;
	}
	glGetBooleanv(0x0c23, mask);            /* GL_COLOR_WRITEMASK */
	glColorMask(1, 1, 1, 1);
	canvas_blit(e, from, canvas_tex, canvas_w, canvas_h);
	glColorMask(mask[0], mask[1], mask[2], mask[3]);
	scan_copied++;
}

/*
 * A framebuffer of CoreAnimation's display surfaces about to be drawn into or read from: it has the
 * canvas of now (scan_refb() knows only the framebuffers noted since the canvas began; another one
 * still holding an older scanout surface put draws and reads of this frame there - bands in the
 * app switcher, run sdt1). Checked once per framebuffer and turn.
 */
static void
scan_fixfb(struct eagl *e)
{
	static GLuint fbs[8];
	static unsigned gens[8], next;
	GLuint fb = e->framebuffer;
	GLint kind = 0, name = 0;
	int slot = -1;

	if (canvas_tex == 0 || canvas_e != e || fb == 0 || !canvas_has(e->colour)) {
		return;
	}
	for (int i = 0; i < 8; i++) {
		if (fbs[i] == fb) {
			if (gens[i] == scan_gen) {
				return;
			}
			slot = i;
			break;
		}
	}
	if (slot < 0) {
		slot = (int)(next++ % 8);
	}
	glGetFramebufferAttachmentParameteriv(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_FRAMEBUFFER_ATTACHMENT_OBJECT_TYPE, &kind);
	if (kind == GL_TEXTURE) {
		glGetFramebufferAttachmentParameteriv(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_FRAMEBUFFER_ATTACHMENT_OBJECT_NAME, &name);
		if ((GLuint)name != canvas_tex) {
			(glFramebufferTexture2D)(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, canvas_tex, 0);
			canvas_note_fb(fb, e->colour);
			scan_fbfix++;
		}
	}
	fbs[slot] = fb;
	gens[slot] = scan_gen;
}

/* the frame's end: the display surface `image` names the scanout surface the canvas is (true), or the copy goes on */
static bool
scan_shown(struct eagl *e, struct image *image)
{
	if (!scan_direct || scan_cur < 0 || canvas_tex != scans[scan_cur].texture || canvas_e != e ||
	    image->surface == NULL || !canvas_has(image->texture)) {
		return false;
	}
	if (scan_pend != 0) {
		scan_resolve(e, false);         /* (nothing was drawn on the new canvas: it shows the last frame) */
	}
	scan_name(image->surface, IOSurfaceGetID(scans[scan_cur].surface));
	scan_last = scan_cur;
	scan_copies++;
	return true;
}

/*
 * lavender: CoreAnimation draws only the damage since the frame before and leaves the rest of the
 * surface as it is, but the display's two surfaces take turns: the rest is two frames old.''')

sub('''		if (!image->drawn) {
			preserve_frame(e, image);       /* lavender: the frame starts from the last one */
		}''', '''		if (!image->drawn) {
			preserve_frame(e, image);       /* lavender: the frame starts from the last one */
		}
		if (scan_direct) {
			scan_fixfb(e);                  /* lavender: patch_scandirect.py */
		}''')
sub('''	clear_now(e);
	if (e->groups != NULL) {
		group_read(e, e->colour);
		if (target == GL_TEXTURE_2D && e->unit < 8) {''', '''	clear_now(e);
	if (scan_direct) {
		scan_fixfb(e);                          /* lavender: patch_scandirect.py - a read of the canvas */
	}
	if (e->groups != NULL) {
		group_read(e, e->colour);
		if (target == GL_TEXTURE_2D && e->unit < 8) {''')

# ---- glmemo's first canvas entry decides (memo_entry: covers = a full colour clear or an opaque full draw)
sub('''	if (m->entries == 0) {
		m->base_free = covers;
	}''', '''	if (m->entries == 0) {
		m->base_free = covers;
		if (scan_pend != 0) {
			scan_resolve(canvas_e, covers);         /* lavender: patch_scandirect.py */
		}
	}''')

# ---- whatever drew first without glmemo's say: the last frame in before it is drawn
for old in ['''	bool memo_skip = memo_on && memo_draw(e, mode, first, count, 0, NULL);  /* lavender: patch_memo.py */
''', '''	bool memo_skip = memo_on && memo_draw(e, mode, 0, count, type, indices);        /* lavender: patch_memo.py */
''', '''	bool memo_skip = memo_on && memo_clear(e, mask);       /* lavender: patch_memo.py (glmemo=2: a cached clear) */
''']:
    sub(old, old + '''	if (scan_pend != 0) {
		scan_resolve(e, false);                 /* lavender: patch_scandirect.py */
	}
''')

# ---- glmemo follows the canvas by its texture: the new one holds what the old one did
sub('''/* frame_end(): a display frame goes out (not put off) - compared with the one before; what follows is the next */''',
    '''/* lavender (patch_scandirect.py): the canvas moved to another texture - it holds what the old one held */
static void
memo_canvas_moved(struct eagl *e, GLuint from, GLuint to)
{
	struct memo *m = e->memo;
	struct memo_tex *a, *b;
	GLuint name;

	if (m == NULL || (a = memo_tex(m, from)) == NULL || (b = memo_tex(m, to)) == NULL || a == b) {
		return;
	}
	name = b->name;
	*b = *a;
	b->name = name;
}

/* frame_end(): a display frame goes out (not put off) - compared with the one before; what follows is the next */''')

open(path, 'w', newline='\n').write(s)
print('ok')
