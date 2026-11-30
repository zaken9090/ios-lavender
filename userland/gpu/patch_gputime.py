r"""lavender: glgputime=1 (diagnostic) - the GPU's time per kind of pass, by timer queries (GL_TIME_ELAPSED).

A pass runs from one glBindFramebuffer (of what is drawn into) to the next or to the display frame's end;
its kind: "display" (the canvas, as eagl knows it), "big" (an offscreen target of 0.5 Mpx or more) or
"small". Results are read 4 frames later (no wait). Only the first context that ends a display frame is
followed. A line a second:
  redwood-gl: gputime: F frames, display D ms/frame (N passes), big B ms (M), small S ms (K), total T ms

usage: python patch_gputime.py EAGL_C   (after patch_memo.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub(r'''static void frame_functions(struct eagl *e);
static bool who_put_off(struct image *image);''', r'''static void frame_functions(struct eagl *e);
static bool who_put_off(struct image *image);

/* lavender (patch_gputime.py): GPU time per kind of pass, glgputime=1 */
#define GT_SLOTS 4
#define GT_MAX 256
static int gt_on;
static void *gt_ctx;
static struct {
	void (*gen)(GLsizei, GLuint *);
	void (*begin)(GLenum, GLuint);
	void (*end)(GLenum);
	void (*getuiv)(GLuint, GLenum, GLuint *);
	void (*get64)(GLuint, GLenum, uint64_t *);
	GLuint q[GT_SLOTS][GT_MAX];
	uint8_t kind[GT_SLOTS][GT_MAX];
	unsigned n[GT_SLOTS];
	unsigned slot, frames, active, lost;
	uint64_t ns[3], passes[3], said;
	bool ready, failed;
} gt;

static bool
gt_init(void)
{
	if (gt.ready || gt.failed) {
		return gt.ready;
	}
	gt.gen = (void (*)(GLsizei, GLuint *))dlsym(RTLD_DEFAULT, "glGenQueries");
	gt.begin = (void (*)(GLenum, GLuint))dlsym(RTLD_DEFAULT, "glBeginQuery");
	gt.end = (void (*)(GLenum))dlsym(RTLD_DEFAULT, "glEndQuery");
	gt.getuiv = (void (*)(GLuint, GLenum, GLuint *))dlsym(RTLD_DEFAULT, "glGetQueryObjectuiv");
	gt.get64 = (void (*)(GLuint, GLenum, uint64_t *))dlsym(RTLD_DEFAULT, "glGetQueryObjectui64v");
	if (gt.get64 == NULL) {
		gt.get64 = (void (*)(GLuint, GLenum, uint64_t *))dlsym(RTLD_DEFAULT, "glGetQueryObjectui64vEXT");
	}
	if (gt.get64 == NULL) {
		/* not a static export of libOSMesa: through the library's own lookup (the GL dispatch has it) */
		void *(*gpa)(const char *) = (void *(*)(const char *))dlsym(RTLD_DEFAULT, "OSMesaGetProcAddress");
		if (gpa != NULL && (gt.get64 = (void (*)(GLuint, GLenum, uint64_t *))gpa("glGetQueryObjectui64v")) == NULL) {
			gt.get64 = (void (*)(GLuint, GLenum, uint64_t *))gpa("glGetQueryObjectui64vEXT");
		}
	}
	if (gt.gen == NULL || gt.begin == NULL || gt.end == NULL || gt.getuiv == NULL || gt.get64 == NULL) {
		gt.failed = true;
		say("redwood-gl: gputime: no timer query entry points\n");
		return false;
	}
	for (unsigned i = 0; i < GT_SLOTS; i++) {
		gt.gen(GT_MAX, gt.q[i]);
	}
	(void)glGetError();
	gt.ready = true;
	return true;
}

/* the pass that starts now (after a framebuffer bind), of this kind */
static void
gt_pass(struct eagl *e, unsigned kind)
{
	if (!gt_on || !gt_init()) {
		return;
	}
	if (gt_ctx == NULL && kind == 0) {
		gt_ctx = e;                     /* the context that draws into the display */
	}
	if (gt_ctx != (void *)e) {
		return;
	}
	if (gt.active) {
		gt.end(0x88BF);                         /* GL_TIME_ELAPSED */
		gt.active = 0;
	}
	unsigned s = gt.slot;
	if (gt.n[s] >= GT_MAX) {
		gt.lost++;
		return;
	}
	gt.kind[s][gt.n[s]] = (uint8_t)kind;
	gt.begin(0x88BF, gt.q[s][gt.n[s]]);
	if (glGetError() != 0) {           /* (GL_NO_ERROR) */
		gt.failed = true;
		gt.ready = false;
		say("redwood-gl: gputime: GL_TIME_ELAPSED queries refused by the library\n");
		return;
	}
	gt.n[s]++;
	gt.active = 1;
}

/* frame_end(): close the frame's last pass, read the frame of GT_SLOTS - 1 frames ago */
static void
gt_frame(struct eagl *e)
{
	if (!gt_on || !gt_init()) {
		return;
	}
	if (gt_ctx != (void *)e) {
		return;
	}
	/* only the end of a display frame (a display-sized target drawn), not every flush */
	bool shown = false;
	for (unsigned i = 0; i < e->image_count && !shown; i++) {
		struct image *im = &e->images[i];
		shown = im->target && im->drawn && im->width >= 800 && im->height >= 1700;
	}
	if (!shown) {
		return;
	}
	if (gt.active) {
		gt.end(0x88BF);
		gt.active = 0;
	}
	gt.slot = (gt.slot + 1) % GT_SLOTS;
	unsigned s = gt.slot;                   /* the oldest: its results are in by now (else skipped) */
	if (gt.n[s] != 0) {
		/* (GL_QUERY_RESULT_AVAILABLE stays false with the threaded context: the result is asked for; a frame
		 * GT_SLOTS - 1 back has long been drawn) */
		for (unsigned i = 0; i < gt.n[s]; i++) {
			uint64_t ns = 0;
			gt.get64(gt.q[s][i], 0x8866, &ns);              /* GL_QUERY_RESULT */
			gt.ns[gt.kind[s][i]] += ns;
			gt.passes[gt.kind[s][i]]++;
		}
		gt.frames++;
	}
	gt.n[s] = 0;
	uint64_t now = now_us();
	if (now - gt.said >= 1000000) {
		double f = gt.frames ? gt.frames : 1;
		say("redwood-gl: gputime: %u frames, display %.2f ms/frame (%.1f passes), big %.2f ms (%.1f), small %.2f ms (%.1f), "
		    "total %.2f ms; unread %u\n", gt.frames, gt.ns[0] / f / 1e6, gt.passes[0] / f, gt.ns[1] / f / 1e6, gt.passes[1] / f,
		    gt.ns[2] / f / 1e6, gt.passes[2] / f, (gt.ns[0] + gt.ns[1] + gt.ns[2]) / f / 1e6, gt.lost);
		bzero(gt.ns, sizeof(gt.ns));
		bzero(gt.passes, sizeof(gt.passes));
		gt.frames = gt.lost = 0;
		gt.said = now;
	}
}''')
sub(r'''	clear_now(e);
	if (memo_on) {
		memo_present(e);                /* lavender: patch_memo.py - a display frame's end */''', r'''	clear_now(e);
	gt_frame(e);                            /* lavender: patch_gputime.py */
	if (memo_on) {
		memo_present(e);                /* lavender: patch_memo.py - a display frame's end */''')
sub(r'''			e->colour = canvas_unmap_fb(framebuffer, (GLuint)name);       /* lavender: patch_canvas.py */''', r'''			e->colour = canvas_unmap_fb(framebuffer, (GLuint)name);       /* lavender: patch_canvas.py */
			if (gt_on) {
				gt_pass(e, gt_kind(e));         /* lavender: patch_gputime.py */
			}''')
sub(r'''		sum_stat = strstr(arguments, "glsumstat=1") != NULL;        /* lavender: patch_sumstat.py */''', r'''		sum_stat = strstr(arguments, "glsumstat=1") != NULL;        /* lavender: patch_sumstat.py */
		gt_on = strstr(arguments, "glgputime=1") != NULL;           /* lavender: patch_gputime.py */''')
sub(r'''static void
my_glBindFramebuffer(void *context, GLenum target, GLuint framebuffer)
{''', r'''/* lavender (patch_gputime.py): the kind of what is drawn into now */
static unsigned
gt_kind(struct eagl *e)
{
	GLuint colour = e->framebuffer != 0 ? e->colour : 0;
	struct image *image = colour != 0 && e->image_count != 0 ? image_of(e, colour) : NULL;
	uint64_t px = 0;

	if (image != NULL) {
		if (image->target && image->width >= 800 && image->height >= 1700) {
			return 0;
		}
		px = (uint64_t)image->width * image->height;
	} else if (colour != 0 && e->memo != NULL) {
		struct memo_tex *t = memo_tex(e->memo, colour);
		px = t != NULL ? (uint64_t)t->w * t->h : 0;
	}
	return px >= 500000 ? 1 : 2;
}

static void
my_glBindFramebuffer(void *context, GLenum target, GLuint framebuffer)
{''')
open(path, 'w', newline='\n').write(s)
print('ok')
