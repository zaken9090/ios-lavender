"""lavender: glmemo also leaves out the offscreen passes of the cached prefix (eagl.c, boot-arg glmemo_group=1).

A GL trace of slow home-screen swipes (run tr3, 2026-12-01) shows every display frame beginning with the
wallpaper: a 256x1 gradient, two images, and an offscreen group of 1082x1226 (4 draws: two 650x683 and
1105x1160 images, ~5 Mpx a frame of the ~18 the GPU passes) that one canvas draw then composites. glmemo=2
leaves out the canvas draws of that prefix (they are replaced by a copy of the canvas as they left it) but
draws the group each frame (offscreen work "must run"): its texture comes from CoreAnimation's pool (a
different one most frames) and its only reader is the composite that is not drawn.

Now, while the prefix is being left out (memo skipping), an offscreen draw or clear that can be recorded is
recorded like a canvas draw - with its target texture - and not drawn; its texture is marked "stale" (its
content id moves on as if it had been drawn). The records are drawn, in order and each into its own target
(memo_replay), as soon as anything needs what they would have made: a mismatch in the prefix (as before), a
draw or copy that is not itself left out sampling a stale texture, a write into one, a write into a texture
a record samples (memo_writing, as before). When the prefix completes, the canvas records go as before and
the offscreen ones are kept until the frame ends ("held"); at the end they are dropped and their textures
stay stale: a later sampling of such a texture cannot be made right - counted as "lost" (should stay 0).

Line a second: "redwood-gl: memo group: D offscreen draws left out (M materialised, F frames held to the
end), L lost".

usage: python patch_memogroup.py EAGL_C   (after patch_xr.py: last of eagl.c's in userland.yml)
"""
import sys

path = sys.argv[1]
s = open(path, newline='').read()
NL = chr(92) + 'n'


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''static int memo_on = 2;''', '''static int memo_group;                  /* lavender: boot-arg glmemo_group=1 - offscreen passes of the cached prefix left out too (patch_memogroup.py) */
struct memo;
static void memo_materialise(struct eagl *e, struct memo *m);
static int memo_on = 2;''')
sub('''		memo_on = strstr(arguments, "glmemo=0") != NULL ? 0 : strstr(arguments, "glmemo=1") != NULL ? 1 : 2;     /* lavender: patch_memo.py */''',
    '''		memo_on = strstr(arguments, "glmemo=0") != NULL ? 0 : strstr(arguments, "glmemo=1") != NULL ? 1 : 2;     /* lavender: patch_memo.py */
		memo_group = strstr(arguments, "glmemo_group=1") != NULL;       /* lavender: patch_memogroup.py */''')

# ---- state
sub('''	uint8_t used;                   /* 0 free, 1 in use, 2 deleted */
};''', '''	uint8_t used;                   /* 0 free, 1 in use, 2 deleted */
	uint8_t stale;                  /* (patch_memogroup.py) 1: offscreen draws into it held as records; 2: dropped unmade */
};''')
sub('''	GLsizei count;
	uint32_t idx_off;
};''', '''	GLsizei count;
	uint32_t idx_off;
	GLuint target;                  /* (patch_memogroup.py) 0: the canvas; else the offscreen texture drawn into */
};''')
sub('''	unsigned ncow;
};''', '''	unsigned ncow;
	/* (patch_memogroup.py) offscreen records of the prefix */
	GLuint def[16];                 /* their target textures */
	unsigned ndef;
	bool held, deferring;           /* held: only offscreen records left, after the prefix completed */
	unsigned g_left, g_made, g_held, g_lost;
	uint64_t g_said;
};''')

# ---- the writes that draw the records first: also while they are held after the prefix, and into a stale texture
sub('''	if (t != NULL && m->skipping && m->nrecs != 0 && t->pend == m->frame + 1) {''',
    '''	if (t != NULL && m->ndef != 0 && !m->deferring && (t->stale == 1 || t->pend == m->frame + 1)) {
		memo_materialise(e, m);                 /* (patch_memogroup.py: what is held made first, the prefix still left out) */
	}
	if (t != NULL && (m->skipping || m->held) && m->nrecs != 0 && t->pend == m->frame + 1) {''')
sub('''	if (m != NULL && m->skipping && m->nrecs != 0) {
		memo_writing(e, m, memo_tex(m, texture), cause);''', '''	if (m != NULL && (m->skipping || m->held) && m->nrecs != 0) {
		memo_writing(e, m, memo_tex(m, texture), cause);''')
sub('''	if (program < MEMO_PROGRAMS && m->skipping && m->nrecs != 0 && m->ppend[program] == m->frame + 1) {''',
    '''	if (program < MEMO_PROGRAMS && (m->skipping || m->held) && m->nrecs != 0 && m->ppend[program] == m->frame + 1) {''')

# ---- replay: each record into its own target
sub('''	clear_now(e);
	memo_target(m, e, &display, &tw, &th);
	rebind = !display || canvas_map(e->colour) != m->skip_dst;
	if (rebind) {''', '''	clear_now(e);
	memo_target(m, e, &display, &tw, &th);
	rebind = !display || canvas_map(e->colour) != m->skip_dst || m->ndef != 0;
	if (m->ndef != 0) {
		/* (patch_memogroup.py) records into offscreen textures among them: each into its own target */
		GLuint at = ~0u;
		static unsigned told;

		if (told++ < 6) {
			say("redwood-gl: memo group: all %u records drawn (%u targets; skipping %d, held %d, entry %u)''' + NL + '''",
			    m->nrecs, m->ndef, m->skipping, m->held, m->entries);
		}

		glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &read);
		glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
		if (e->writer == 0) {
			glGenFramebuffers(1, &e->writer);
		}
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, e->writer);
		for (unsigned i = 0; i < m->nrecs; i++) {
			GLuint want = m->recs[i].target != 0 ? m->recs[i].target : m->skip_dst;

			if (want != at) {
				(glFramebufferTexture2D)(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, want, 0);
				at = want;
			}
			bad += !memo_replay_one(e, m, &m->recs[i]);
		}
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
		for (unsigned i = 0; i < m->ndef; i++) {
			struct memo_tex *d = memo_tex(m, m->def[i]);

			if (d != NULL) {
				d->stale = 0;
			}
		}
		m->ndef = 0;
		m->held = false;
		rebind = false;
		m->sk_replayed += m->nrecs;
		goto replayed;
	}
	if (rebind) {''')
sub('''	if (rebind) {
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
	}
	m->sk_replayed += m->nrecs;
	if (bad != 0) {''', '''	if (rebind) {
		glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
		glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
	}
	m->sk_replayed += m->nrecs;
replayed:
	if (bad != 0) {''')

# ---- the prefix complete: the canvas records go, the offscreen ones are held
sub('''			m->nrecs = 0;
			m->arena_used = 0;
			memo_release_sides(m);
			m->skipping = false;
			m->sk_frames++;''', '''			if (m->ndef != 0) {
				/* (patch_memogroup.py) the offscreen records stay, in order, until the frame ends */
				unsigned k = 0;

				for (unsigned i = 0; i < m->nrecs; i++) {
					if (m->recs[i].target != 0) {
						m->recs[k++] = m->recs[i];
					}
				}
				{
					static unsigned told;

					if (told++ < 6) {
						say("redwood-gl: memo group: prefix done at entry %u with %u records, %u offscreen kept, %u targets''' + NL + '''",
						    j + 1, m->nrecs, k, m->ndef);
					}
				}
				m->nrecs = k;
				m->held = k != 0;
			}
			if (!m->held) {
				m->nrecs = 0;
				m->arena_used = 0;
				memo_release_sides(m);
				m->ndef = 0;
			}
			m->skipping = false;
			m->sk_frames++;''')

# ---- the frame's end: what is still held is dropped, its textures stay stale
sub('''	if (m->skipping) {
		/* (glmemo=2) the frame ended inside the cached prefix: what was left out is drawn now */
		m->sk_mismatch++;
		memo_replay(e, m);
		m->skipping = false;
	}''', '''	if (m->skipping) {
		/* (glmemo=2) the frame ended inside the cached prefix: what was left out is drawn now */
		m->sk_mismatch++;
		memo_replay(e, m);
		m->skipping = false;
	}
	if (m->held) {
		/* (patch_memogroup.py) nothing needed what the offscreen records would have made */
		for (unsigned i = 0; i < m->ndef; i++) {
			struct memo_tex *d = memo_tex(m, m->def[i]);

			if (d != NULL && d->stale == 1) {
				d->stale = 2;
			}
		}
		m->ndef = 0;
		m->held = false;
		m->nrecs = 0;
		m->arena_used = 0;
		memo_release_sides(m);
		m->g_held++;
	}
	if (memo_group) {
		uint64_t now = now_us();

		if (now - m->g_said >= 1000000) {
			if (m->g_said != 0 && (m->g_left | m->g_made | m->g_lost) != 0) {
				say("redwood-gl: memo group: %u offscreen draws left out (%u materialised, %u frames held to the end), %u lost''' + NL + '''",
				    m->g_left, m->g_made, m->g_held, m->g_lost);
			}
			m->g_said = now;
			m->g_left = m->g_made = m->g_held = m->g_lost = 0;
		}
	}''')

# ---- helpers (before memo_draw)
sub('''static bool
memo_draw(struct eagl *e, GLenum mode, GLint first, GLsizei count, GLenum type, const void *indices)
{''', '''/*
 * lavender (patch_memogroup.py): the offscreen records are drawn now, each into its target, and leave the
 * list; the canvas records stay (the prefix is still left out). What the offscreen records sampled is no
 * longer pending (no copy-on-write for it) unless a canvas record samples it too.
 */
static void
memo_materialise(struct eagl *e, struct memo *m)
{
	GLint read = 0, draw = 0;
	GLuint at = ~0u;
	unsigned k = 0, bad = 0;

	if (m->ndef == 0) {
		return;
	}
	clear_now(e);
	glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &read);
	glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
	if (e->writer == 0) {
		glGenFramebuffers(1, &e->writer);
	}
	glBindFramebuffer(GL_DRAW_FRAMEBUFFER, e->writer);
	for (unsigned i = 0; i < m->nrecs; i++) {
		const struct memo_rec *r = &m->recs[i];

		if (r->target == 0) {
			continue;
		}
		if (r->target != at) {
			(glFramebufferTexture2D)(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, r->target, 0);
			at = r->target;
		}
		bad += !memo_replay_one(e, m, r);
	}
	glBindFramebuffer(GL_READ_FRAMEBUFFER, (GLuint)read);
	glBindFramebuffer(GL_DRAW_FRAMEBUFFER, (GLuint)draw);
	for (unsigned i = 0; i < m->nrecs; i++) {
		if (m->recs[i].target != 0) {
			for (unsigned u = 0; u < 8; u++) {
				struct memo_tex *t = m->recs[i].bound[u] != 0 ? memo_tex(m, m->recs[i].bound[u]) : NULL;

				if (t != NULL) {
					t->pend = 0;
				}
			}
		}
	}
	for (unsigned i = 0; i < m->nrecs; i++) {
		if (m->recs[i].target == 0) {
			m->recs[k++] = m->recs[i];
		}
	}
	m->nrecs = k;
	for (unsigned i = 0; i < m->nrecs; i++) {
		for (unsigned u = 0; u < 8; u++) {
			struct memo_tex *t = m->recs[i].bound[u] != 0 ? memo_tex(m, m->recs[i].bound[u]) : NULL;

			if (t != NULL) {
				t->pend = m->frame + 1;
			}
		}
	}
	for (unsigned i = 0; i < m->ndef; i++) {
		struct memo_tex *d = memo_tex(m, m->def[i]);

		if (d != NULL) {
			d->stale = 0;
		}
	}
	m->ndef = 0;
	m->g_made++;
	if (bad != 0) {
		m->sk_unreplayable += bad;
	}
	if (m->held) {
		m->held = false;
		m->nrecs = 0;
		m->arena_used = 0;
		memo_release_sides(m);
	}
}

/*
 * lavender (patch_memogroup.py): `t` is about to be read by something that is not itself left out: what the
 * held records make, first (stale 1); made never (stale 2): counted.
 */
static void
memo_stale_read(struct eagl *e, struct memo *m, struct memo_tex *t)
{
	if (t == NULL || t->stale == 0) {
		return;
	}
	if (t->stale == 2) {
		if (m->g_lost++ < 8) {
			say("redwood-gl: memo group: texture %u read, its offscreen draws were never made''' + NL + '''", t->name);
		}
		t->stale = 0;
		return;
	}
	if (m->ndef != 0) {
		memo_materialise(e, m);
	}
	t->stale = 0;
}

static void
memo_deferred(struct memo *m, struct memo_tex *t, GLuint target)
{
	bool known = false;

	m->recs[m->nrecs - 1].target = target;
	for (unsigned i = 0; i < m->ndef; i++) {
		known |= m->def[i] == target;
	}
	if (!known) {
		m->def[m->ndef++] = target;
	}
	t->stale = 1;
	m->g_left++;
}

static bool
memo_draw(struct eagl *e, GLenum mode, GLint first, GLsizei count, GLenum type, const void *indices)
{''')

sub('''	t = target != 0 ? memo_tex(m, target) : NULL;
	memo_writing(e, m, t, MEMO_W_DRAW);
	if (t != NULL) {
		t->ctid = memo_mix(memo_ctid(m, t), h);
	}
	if (display) {''', '''	t = target != 0 ? memo_tex(m, target) : NULL;
	{
		/* lavender (patch_memogroup.py): an offscreen draw in the left-out prefix is recorded, not drawn */
		bool defer = memo_group && memo_on == 2 && m->skipping && !display && t != NULL && !unknown && m->ndef < 16 &&
		    m->recs != NULL && memo_replayable(m, e, type, indices);

		m->deferring = defer;
		memo_writing(e, m, t, MEMO_W_DRAW);
		m->deferring = false;
		defer = defer && m->skipping;
		if (memo_group && !defer && !(display && m->skipping)) {
			for (unsigned u = 0; u < 8; u++) {
				if (e->bound[u] != 0) {
					memo_stale_read(e, m, memo_tex(m, e->bound[u]));
				}
			}
			if (t != NULL && t->stale == 2) {
				memo_stale_read(e, m, t);       /* (a draw over what was never made) */
			}
		}
		if (t != NULL) {
			t->ctid = memo_mix(memo_ctid(m, t), h);
		}
		if (defer) {
			if (memo_record(e, m, false, 0, mode, count, type, indices, lo, hi)) {
				memo_deferred(m, t, target);
				memo_wrote(m, t);
				return true;
			}
			m->sk_fallback++;
			memo_early(e, m, MEMO_W_DRAW);
		}
	}
	if (display) {''')

sub('''	t = memo_tex(m, target);
	memo_writing(e, m, t, MEMO_W_DRAW);
	if (t != NULL) {
		t->ctid = whole ? memo_mix(0xc1ea4edu, h) : memo_mix(memo_ctid(m, t), h);
	}
	if (display) {''', '''	t = memo_tex(m, target);
	{
		/* lavender (patch_memogroup.py): an offscreen clear in the left-out prefix is recorded, not made */
		bool defer = memo_group && memo_on == 2 && m->skipping && !display && t != NULL && m->ndef < 16 && m->recs != NULL &&
		    (!(m->caps & MEMO_CAP_SCISSOR) || (m->raw_known >> MEMO_SCISSOR & 1));

		m->deferring = defer;
		memo_writing(e, m, t, MEMO_W_DRAW);
		m->deferring = false;
		defer = defer && m->skipping;
		if (memo_group && !defer && t != NULL && t->stale == 2) {
			if (whole) {
				t->stale = 0;           /* (all of it new) */
			} else {
				memo_stale_read(e, m, t);
			}
		}
		if (t != NULL) {
			t->ctid = whole ? memo_mix(0xc1ea4edu, h) : memo_mix(memo_ctid(m, t), h);
		}
		if (defer) {
			if (memo_record(e, m, true, mask, 0, 0, 0, NULL, 0, 0)) {
				memo_deferred(m, t, target);
				memo_wrote(m, t);
				return true;
			}
			m->sk_fallback++;
			memo_early(e, m, MEMO_W_DRAW);
		}
	}
	if (display) {''')

# ---- a copy from a stale texture
sub('''	from = e->framebuffer != 0 && e->colour != 0 ? memo_tex(m, e->colour) : NULL;
	memo_sampled(m, from);''', '''	from = e->framebuffer != 0 && e->colour != 0 ? memo_tex(m, e->colour) : NULL;
	if (memo_group) {
		memo_stale_read(e, m, from);            /* lavender: patch_memogroup.py */
	}
	memo_sampled(m, from);''')

# ---- (diagnostic) entry 15's textures in the first frames, matched or not
sub('''	unsigned j = m->entries - 1;

	if (m->disabled) {
		return false;
	}''', '''	unsigned j = m->entries - 1;

	if (memo_group && j == 14) {
		static unsigned told;

		if (told++ < 40) {
			say("redwood-gl: memo group: entry 15, frame %u: chain %s, skipping %d, held targets %u, program %u''' + NL + '''", m->frame,
			    j < m->cache_p && m->chain == m->cache_chain[j] ? "same" : "differs", m->skipping, m->ndef, e->program);
			for (unsigned u = 0; u < 8; u++) {
				struct memo_tex *b = e->bound[u] != 0 ? memo_tex(m, e->bound[u]) : NULL;

				if (b != NULL) {
					say("redwood-gl: memo group:   unit %u texture %u %ux%u ctid %08x stale %u''' + NL + '''", u, e->bound[u], b->w, b->h,
					    (unsigned)memo_ctid(m, b), b->stale);
				}
			}
		}
	}
	if (m->disabled) {
		return false;
	}''')

# ---- (diagnostic) why the prefix stops matching with offscreen records held
sub('''	} else {
		m->sk_mismatch++;
		if (tw != m->cache_w || th != m->cache_h) {
			memo_invalidate(m);
		}
	}
	memo_replay(e, m);
	m->skipping = false;
	return false;''', '''	} else {
		m->sk_mismatch++;
		if (memo_group && m->ndef != 0) {
			static unsigned told;

			if (told++ < 8) {
				say("redwood-gl: memo group: mismatch at entry %u of %u: chain %s, replayable %d, size %s, canvas %s, cache %d''' + NL + '''",
				    j + 1, m->cache_p, j < m->cache_p && m->chain == m->cache_chain[j] ? "same" : "differs", ok,
				    tw == m->cache_w && th == m->cache_h ? "same" : "differs", canvas_map(e->colour) == m->skip_dst ? "same" : "differs",
				    m->cache_valid);
				for (unsigned u = 0; u < 8; u++) {
					struct memo_tex *b = e->bound[u] != 0 ? memo_tex(m, e->bound[u]) : NULL;
					bool held = false;

					for (unsigned i = 0; i < m->ndef; i++) {
						held |= m->def[i] == e->bound[u];
					}
					if (b != NULL) {
						say("redwood-gl: memo group:   unit %u texture %u %ux%u ctid %08x stale %u%s program %u''' + NL + '''", u,
						    e->bound[u], b->w, b->h, (unsigned)memo_ctid(m, b), b->stale, held ? " (held target)" : "", e->program);
					}
				}
			}
		}
		if (tw != m->cache_w || th != m->cache_h) {
			memo_invalidate(m);
		}
	}
	memo_replay(e, m);
	m->skipping = false;
	return false;''')

open(path, 'w', newline='\n').write(s)
print('ok')
