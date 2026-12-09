"""lavender: Venus sessions follow a "sequence changed, resources do not fit" event (patch 1331).

After the parameter sets Venus sends SEQUENCE_CHANGED. With "resources fit" SESSION_CONTINUE is the whole
answer (every H.264 stream so far). An HEVC 1080p30 Main stream (run vg2, own libx265 test file) got
"insufficient resources": the driver answered CONTINUE all the same, the firmware said "vDec_Continue: Load
Resources failed due to internal buffer attachment" and decoded nothing - a black picture whose clock ran.

Now, as Linux's vdec (venus_helper_intbufs_realloc) does before its hfi_session_continue: the buffer
requirements are asked again, the output count and size are stated again, every scratch buffer (types
0x1000001 / 0x1000005 / 0x1000006) is released and set anew in the sizes Venus now states, the persist buffers
stay, then CONTINUE. All of it runs in the message pump (no waiting command there): the event sends the
question, the PROPERTY_INFO answer does the rest. Released scratch pages stay allocated until the session
ends (Venus is told to let go, nobody waits for its answer). A stream this cannot follow (other picture
layout than the pool's surfaces, more outputs than the pool has, bigger pictures) ends the session with an
error for every frame in flight, as before for a session error.

boot-args: lv_venus_reconf=0 answers plain CONTINUE as before (default 1).

usage: python mk_venusreconf.py XNU_TREE   (after mk_rebootguard.py)
"""
import sys

tree = sys.argv[1]
path = f'{tree}/iokit/Kernel/arm/LavenderVenus.cpp'
s = open(path, newline='').read()


def sub(old, new):
    global s
    assert s.count(old) == 1, (old[:70], s.count(old))
    s = s.replace(old, new)


sub('''#define D5_NINT             12                  /* internal buffers */''',
    '''#define D5_NINT             24                  /* internal buffers (released scratch ones stay until the end) */''')
sub('''	unsigned nin, nintl, npool;
''', '''	unsigned nin, nintl, npool;
	uint32_t itype[D5_NINT], reconf;        /* mk_venusreconf.py: each internal buffer's type; 1 = requirements asked */
''')
sub('''static uint32_t s_d5_direct = 1, s_d5_log = 8;''',
    '''static uint32_t s_d5_direct = 1, s_d5_log = 8, s_d5_reconf = 1;''')
sub('''	PE_parse_boot_argn("lv_d5_log", &s_d5_log, sizeof(s_d5_log));''',
    '''	PE_parse_boot_argn("lv_d5_log", &s_d5_log, sizeof(s_d5_log));
	PE_parse_boot_argn("lv_venus_reconf", &s_d5_reconf, sizeof(s_d5_reconf));''')

# a new session starts clean; the internal buffers remember their type
sub('''	s->nrel = 0;
	s->dead = false;
	s->codec = codec == 2 ? 0x2 : codec == 3 ? 0x2000 : 0;''', '''	s->nrel = 0;
	s->dead = false;
	s->reconf = 0;
	s->codec = codec == 2 ? 0x2 : codec == 3 ? 0x2000 : 0;''')
sub('''				s->nintl++;
				const uint32_t sb[] = { 36, 0x11002, s->sid, r->type, b->size, 0, b->size, 1, b->iova };''',
    '''				s->itype[s->nintl] = r->type;
				s->nintl++;
				const uint32_t sb[] = { 36, 0x11002, s->sid, r->type, b->size, 0, b->size, 1, b->iova };''')

# the second step, before d5_msg
sub('''/* messages of the D5500 sessions (pump thread, lock held) */
static bool
d5_msg(const uint32_t *p, uint32_t dw)
{''', '''/*
 * lavender (mk_venusreconf.py): SEQUENCE_CHANGED with resources that do not fit, second step (pump thread,
 * lock held). s->req holds what Venus states now. As venus_helper_intbufs_realloc() of Linux: the scratch
 * buffers are released and set anew, the persist ones stay; then SESSION_CONTINUE.
 */
static void
d5_reconf(struct d5sess *s)
{
	static const uint32_t scratch[] = { 0x1000001, 0x1000005, 0x1000006 };
	const struct vreq *rout = d5_req(s, 2);
	uint32_t gone = 0, ikb = 0, had = s->nintl;
	bool ok = rout != NULL && rout->size <= s->outsize && rout->cmin <= s->npool;

	s->reconf = 0;
	if (ok) {
		d5_prop(s, 0x201001, 2, s->npool, 0, 2);        /* BUFFER_COUNT_ACTUAL, output */
		d5_prop(s, 0x20100c, 2, s->outsize, 0, 2);      /* BUFFER_SIZE_ACTUAL, output */
	}
	for (uint32_t i = 0; ok && i < had; i++) {
		struct d5buf *b = &s->intl[i];
		if (b->iova == 0 || (s->itype[i] != scratch[0] && s->itype[i] != scratch[1] && s->itype[i] != scratch[2])) {
			continue;
		}
		/* RELEASE_BUFFERS: type, size, extradata, response wanted, one buffer */
		const uint32_t rb[] = { 36, 0x21100b, s->sid, s->itype[i], b->size, 0, 1, 1, b->iova };
		cmd_write(rb);
		s->itype[i] = 0;                        /* its pages stay until the session ends */
		gone++;
	}
	for (unsigned k = 0; ok && k < 3; k++) {
		const struct vreq *r = d5_req(s, scratch[k]);
		if (r == NULL || r->size == 0) {
			continue;
		}
		for (uint32_t j = 0; ok && j < MAX(r->cactual, 1u); j++) {
			struct d5buf *b = &s->intl[s->nintl];
			if (s->nintl >= D5_NINT || !d5_alloc(b, r->size)) {
				LOG("D5 %s: no memory for scratch buffer %#x (%#x bytes)", s->who, r->type, r->size);
				ok = false;
				break;
			}
			s->itype[s->nintl] = r->type;
			s->nintl++;
			const uint32_t sb[] = { 36, 0x11002, s->sid, r->type, b->size, 0, b->size, 1, b->iova };
			cmd_write(sb);
			ikb += b->size / 1024;
		}
	}
	if (!ok) {
		LOG("t=%u D5 %s: the new sequence does not fit this session (Venus wants %u outputs of %#x, min %u; the pool has %u of %#x):"
		    " session ended with errors", ms(), s->who, rout ? rout->cactual : 0, rout ? rout->size : 0, rout ? rout->cmin : 0,
		    s->npool, s->outsize);
		s->dead = true;
		s->errs++;
		for (unsigned i = 0; i < D5_TAGS; i++) {
			if (s->tag[i].busy) {
				d5_complete(s, &s->tag[i], s->tag[i].idx, kIOReturnError);
			}
		}
		return;
	}
	LOG("t=%u D5 %s: reconfigured: Venus wants %u outputs of %#x (min %u, pool %u), %u scratch buffers released, %u KB set:"
	    " continue", ms(), s->who, rout->cactual, rout->size, rout->cmin, s->npool, gone, ikb);
	const uint32_t c[3] = { 12, 0x21100d, s->sid };
	cmd_write(c);
}

/* messages of the D5500 sessions (pump thread, lock held) */
static bool
d5_msg(const uint32_t *p, uint32_t dw)
{''')

# the requirements' answer runs the second step
sub('''			for (uint32_t i = 5; i + 8 <= dw && s->nreq < 12; i += 8) {
				memcpy(&s->req[s->nreq++], &p[i], sizeof(struct vreq));
			}
		}
		break;
	case 0x21001:                           /* EVENT: id, data 1, data 2, ext */''',
    '''			for (uint32_t i = 5; i + 8 <= dw && s->nreq < 12; i += 8) {
				memcpy(&s->req[s->nreq++], &p[i], sizeof(struct vreq));
			}
			if (s->reconf == 1) {
				d5_reconf(s);           /* mk_venusreconf.py */
			}
		}
		break;
	case 0x21001:                           /* EVENT: id, data 1, data 2, ext */''')

# the event: fits -> CONTINUE; does not fit -> ask the requirements (ext: 0x1001, buffer type, width, height, ...)
sub('''			LOG("t=%u D5 %s: sequence %s (ext %08x %08x %08x %08x): continue", ms(), s->who,
			    p[4] == 0x1000001 ? "fits" : "NEEDS MORE BUFFERS", dw > 6 ? p[6] : 0, dw > 7 ? p[7] : 0,
			    dw > 8 ? p[8] : 0, dw > 9 ? p[9] : 0);
			uint32_t c[3] = { 12, 0x21100d, s->sid };
			cmd_write(c);''',
    '''			bool fits = p[4] == 0x1000001 || s_d5_reconf == 0;
			LOG("t=%u D5 %s: sequence %s (%u properties, ext %08x %08x %08x %08x %08x %08x %08x %08x): %s", ms(), s->who,
			    p[4] == 0x1000001 ? "fits" : "NEEDS OTHER BUFFERS", p[5], dw > 6 ? p[6] : 0, dw > 7 ? p[7] : 0,
			    dw > 8 ? p[8] : 0, dw > 9 ? p[9] : 0, dw > 10 ? p[10] : 0, dw > 11 ? p[11] : 0, dw > 12 ? p[12] : 0,
			    dw > 13 ? p[13] : 0, fits ? "continue" : "requirements asked");
			if (fits) {
				uint32_t c[3] = { 12, 0x21100d, s->sid };
				cmd_write(c);
			} else {
				/* the picture's layout in the pool's surfaces must stay (mk_venusreconf.py) */
				uint32_t nw = dw > 9 && p[6] == 0x1001 ? p[8] : s->w, nh = dw > 9 && p[6] == 0x1001 ? p[9] : s->h;
				if (((nw + 127) & ~127u) != s->ystride || ((nh + 31) & ~31u) != s->ysc ||
				    ((((nh + 1) >> 1) + 15) & ~15u) != s->uvsc) {
					LOG("t=%u D5 %s: the new sequence is %ux%u, the pool's surfaces are laid out for %ux%u:"
					    " session ended with errors", ms(), s->who, nw, nh, s->w, s->h);
					s->dead = true;
					s->errs++;
					for (unsigned i = 0; i < D5_TAGS; i++) {
						if (s->tag[i].busy) {
							d5_complete(s, &s->tag[i], s->tag[i].idx, kIOReturnError);
						}
					}
				} else {
					const uint32_t gp[] = { 20, 0x211009, s->sid, 1, 0x202001 };
					s->reconf = 1;
					cmd_write(gp);
				}
			}''')

open(path, 'w', newline='\n').write(s)
print('mk_venusreconf: ok')
