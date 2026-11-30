r"""lavender: glmemopass=1 (measuring only) - how much of CoreAnimation's offscreen work repeats the frame before.

memo (patch_memo.py) keeps a content id per texture: a full colour clear starts it afresh from the clear's
signature, every draw mixes its signature (state, program and uniforms, sampled textures' ids, vertices) in. An
offscreen pass (consecutive draws/clears into one offscreen target) whose target holds the same id after it as
before it drew exactly the picture that was already there: it could be left out. A line a second:
  redwood-gl: memopass: P passes (D draws, X Mpx of targets), unchanged U (UD draws, UX Mpx)

usage: python patch_memopass.py EAGL_C   (after patch_memo.py)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub(r'''/* a draw (true: glmemo=2 leaves it out) */
static bool
memo_draw(''', r'''/* lavender (patch_memopass.py): offscreen passes that leave their target as it was */
static int memo_pass_stat;
static struct {
	GLuint target;
	uint64_t start;
	unsigned draws;
	uint64_t px;
	unsigned passes, same, d_all, d_same, any, d_any;
	uint64_t px_all, px_same, said, px_any;
	uint64_t prev[512], cur[512];   /* end ids of the last frame's passes / this frame's (open hash, 0 = free) */
} mp;

static bool
memo_pass_had(const uint64_t *set, uint64_t id)
{
	for (unsigned i = 0, h = (unsigned)(id ^ (id >> 29)) & 511; i < 512; i++, h = (h + 1) & 511) {
		if (set[h] == id) {
			return true;
		}
		if (set[h] == 0) {
			return false;
		}
	}
	return false;
}

static void
memo_pass_put(uint64_t *set, uint64_t id)
{
	for (unsigned i = 0, h = (unsigned)(id ^ (id >> 29)) & 511; i < 400 && id != 0; i++, h = (h + 1) & 511) {
		if (set[h] == id || set[h] == 0) {
			set[h] = id;
			return;
		}
	}
}

static void
memo_pass_close(struct memo *m)
{
	if (mp.target != 0) {
		struct memo_tex *t = memo_tex(m, mp.target);
		mp.passes++;
		mp.d_all += mp.draws;
		mp.px_all += mp.px;
		if (t != NULL && t->ctid == mp.start) {
			mp.same++;
			mp.d_same += mp.draws;
			mp.px_same += mp.px;
		}
		if (t != NULL && memo_pass_had(mp.prev, t->ctid)) {
			mp.any++;               /* the same picture was made by some pass of the last frame */
			mp.d_any += mp.draws;
			mp.px_any += mp.px;
		}
		if (t != NULL) {
			memo_pass_put(mp.cur, t->ctid);
		}
	}
	mp.target = 0;
}

/* before a draw / clear changes the target's id */
static void
memo_pass_note(struct memo *m, GLuint target, struct memo_tex *t, bool display, GLsizei tw, GLsizei th)
{
	if (!memo_pass_stat) {
		return;
	}
	if (target != mp.target) {
		memo_pass_close(m);
		if (!display && t != NULL) {
			mp.target = target;
			mp.start = memo_ctid(m, t);
			mp.draws = 0;
			mp.px = 0;
		}
	}
	if (mp.target != 0) {
		mp.draws++;
		mp.px += (uint64_t)(tw > 0 ? tw : 0) * (uint64_t)(th > 0 ? th : 0);
	}
}

static void
memo_pass_frame(struct memo *m)
{
	if (!memo_pass_stat) {
		return;
	}
	memo_pass_close(m);
	memcpy(mp.prev, mp.cur, sizeof(mp.prev));
	bzero(mp.cur, sizeof(mp.cur));
	uint64_t now = now_us();
	if (now - mp.said >= 1000000) {
		say("redwood-gl: memopass: %u passes (%u draws, %.1f Mpx of targets), unchanged %u (%u draws, %.1f Mpx), "
		    "as some pass of the last frame %u (%u draws, %.1f Mpx)\n",
		    mp.passes, mp.d_all, (double)mp.px_all / 1e6, mp.same, mp.d_same, (double)mp.px_same / 1e6,
		    mp.any, mp.d_any, (double)mp.px_any / 1e6);
		mp.passes = mp.same = mp.d_all = mp.d_same = mp.any = mp.d_any = 0;
		mp.px_all = mp.px_same = mp.px_any = 0;
		mp.said = now;
	}
}

/* a draw (true: glmemo=2 leaves it out) */
static bool
memo_draw(''')
sub(r'''	t = target != 0 ? memo_tex(m, target) : NULL;
	memo_writing(e, m, t, MEMO_W_DRAW);''', r'''	t = target != 0 ? memo_tex(m, target) : NULL;
	memo_pass_note(m, target, t, display, tw, th);         /* lavender: patch_memopass.py */
	memo_writing(e, m, t, MEMO_W_DRAW);''')
sub(r'''	t = memo_tex(m, target);
	memo_writing(e, m, t, MEMO_W_DRAW);''', r'''	t = memo_tex(m, target);
	memo_pass_note(m, target, t, display, tw, th);         /* lavender: patch_memopass.py */
	memo_writing(e, m, t, MEMO_W_DRAW);''')
sub(r'''	if (m == NULL) {
		return;
	}
	for (unsigned i = 0; i < e->image_count; i++) {
		struct image *image = &e->images[i];

		if (image->target && image->drawn && image->width >= 1000 && image->height >= 2000 &&''', r'''	if (m == NULL) {
		return;
	}
	memo_pass_frame(m);                     /* lavender: patch_memopass.py */
	for (unsigned i = 0; i < e->image_count; i++) {
		struct image *image = &e->images[i];

		if (image->target && image->drawn && image->width >= 1000 && image->height >= 2000 &&''')
sub(r'''		memo_on = strstr(arguments, "glmemo=0") != NULL ? 0 : strstr(arguments, "glmemo=1") != NULL ? 1 : 2;     /* lavender: patch_memo.py */''',
    r'''		memo_on = strstr(arguments, "glmemo=0") != NULL ? 0 : strstr(arguments, "glmemo=1") != NULL ? 1 : 2;     /* lavender: patch_memo.py */
		memo_pass_stat = strstr(arguments, "glmemopass=1") != NULL;  /* lavender: patch_memopass.py */''')
open(path, 'w', newline='\n').write(s)
print('ok')
